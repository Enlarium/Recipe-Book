// Search page (recipe_search.html): a filter sidebar on the left, results on the right.
//
// Every filter lives in the URL (#/search?q=&tag=&ing=&ex=&opt=&n=&time=&unit=&seed=),
// so reloading or going back restores the same search in the same order.
// Each change of filter draws a new random seed: results come back shuffled,
// and paging with the same seed neither repeats nor skips recipes.

import { api } from "../api";
import { ingredientAutocomplete } from "../autocomplete";
import { closeEditor, EditError, openEditor, text } from "../editing";
import { $, debounce, esc, initials, minutes, tagChecklist, tagChips, totalSeconds } from "../dom";
import { setHeaderInfo } from "../header";
import { icon, type IconName } from "../icons";
import { cachedTags, cachedUnits, ingredientNames, loadTags, loadUnits } from "../lookups";
import { createPopover } from "../popover";
import { navigate, recipeHash, replaceHash, searchHash } from "../router";
import { input } from "./recipe-edit";
import type { Ingredient, RecipeSummary, Tag } from "../types";

const PAGE_SIZE = 50;

/** The sidebar's tag buttons and the tag category each one filters on. */
const TAG_BUTTONS = [
  { key: "category", label: "Category", category: "Recipe category" },
  { key: "season", label: "Seasons", category: "Season" },
  { key: "equipment", label: "Equipment", category: "Equipment" },
] as const;

/** Total-time ranges ("low-high" minutes, low exclusive); checked ones OR together. */
const TIME_RANGES: [string, string][] = [
  ["-30", "30 min or less"],
  ["30-60", "30 min – 1 hour"],
  ["60-120", "1–2 hours"],
  ["120-240", "2–4 hours"],
  ["240-", "Over 4 hours"],
];

function timeLabel(range: string): string {
  return TIME_RANGES.find(([v]) => v === range)?.[1] ?? range.replace(/^-(\d+)$/, "$1 min or less").replace(/^(\d+)-$/, "over $1 min");
}

type IngredientKind = "required" | "rejected" | "optional";
const INGREDIENT_KINDS: { kind: IngredientKind; param: string; label: string; hint: string; icon: IconName | null }[] = [
  { kind: "required", param: "ing", label: "Required Ingredients", hint: "all of", icon: "add" },
  { kind: "rejected", param: "ex", label: "Rejected Ingredients", hint: "none of", icon: "block" },
  { kind: "optional", param: "opt", label: "Optional Ingredients", hint: "", icon: null },
];

interface Filters {
  q: string;
  tags: string[];
  required: string[];
  rejected: string[];
  optional: string[];
  n: number; // how many optional ingredients a recipe needs
  times: string[]; // total-time ranges, see TIME_RANGES
  units: string[]; // recipes using any of these units (from the Units tab)
  seed: string;
}


function newSeed(): string {
  return Math.random().toString(36).slice(2, 10);
}

function readFilters(p: URLSearchParams): Filters {
  const n = Number.parseInt(p.get("n") ?? "", 10);
  // Old links carried one upper bound (max=); it reads as a single range.
  const max = Number.parseInt(p.get("max") ?? "", 10);
  const times = p.getAll("time").filter((t) => /^\d*-\d*$/.test(t) && t !== "-");
  if (!times.length && Number.isFinite(max) && max > 0) times.push(`-${max}`);
  return {
    q: p.get("q") ?? "",
    tags: p.getAll("tag"),
    required: p.getAll("ing"),
    rejected: p.getAll("ex"),
    optional: p.getAll("opt"),
    n: Number.isFinite(n) && n >= 0 ? n : 1,
    times: [...new Set(times)],
    units: p.getAll("unit"),
    seed: p.get("seed") || newSeed(),
  };
}

function urlParams(f: Filters): URLSearchParams {
  const p = new URLSearchParams();
  if (f.q) p.set("q", f.q);
  for (const t of f.tags) p.append("tag", t);
  for (const i of f.required) p.append("ing", i);
  for (const i of f.rejected) p.append("ex", i);
  for (const i of f.optional) p.append("opt", i);
  if (f.optional.length) p.set("n", String(f.n));
  for (const t of f.times) p.append("time", t);
  for (const u of f.units) p.append("unit", u);
  p.set("seed", f.seed);
  return p;
}

function apiParams(f: Filters, offset: number): URLSearchParams {
  const p = new URLSearchParams();
  if (f.q.trim()) p.set("q", f.q.trim());
  for (const t of f.tags) p.append("tag", t);
  for (const i of f.required) p.append("ingredient", i);
  for (const i of f.rejected) p.append("exclude_ingredient", i);
  for (const i of f.optional) p.append("optional_ingredient", i);
  if (f.optional.length) p.set("min_optional", String(f.n));
  for (const t of f.times) p.append("time", t);
  for (const u of f.units) p.append("unit", u);
  p.set("seed", f.seed);
  p.set("limit", String(PAGE_SIZE));
  p.set("offset", String(offset));
  return p;
}

function listOf(f: Filters, kind: IngredientKind): string[] {
  return kind === "required" ? f.required : kind === "rejected" ? f.rejected : f.optional;
}

// --- Rendering helpers -------------------------------------------------------

function thumb(r: RecipeSummary): string {
  return r.image_url
    ? `<span class="thumb"><img src="${esc(r.image_url)}" alt="" loading="lazy"></span>`
    : `<span class="thumb placeholder" aria-hidden="true">${esc(initials(r.name))}</span>`;
}

function resultRow(r: RecipeSummary): string {
  const time = minutes(totalSeconds(r));
  return `<li><a class="result" href="${esc(recipeHash(r.id))}">
    ${thumb(r)}
    <span class="result-text">
      <span class="result-name">${esc(r.name)}</span>
      ${r.description ? `<span class="result-desc" title="${esc(r.description)}">${esc(r.description)}</span>` : ""}
    </span>
    <span class="result-tags">${tagChips(r.tags)}${time ? `<span class="tag time">${esc(time)}</span>` : ""}</span>
  </a></li>`;
}

function tagButton(b: (typeof TAG_BUTTONS)[number]): string {
  return `<button type="button" class="tile filter-button" data-tags="${b.key}" aria-haspopup="true"></button>`;
}

/** A filter button's face: the label, or the label over the chosen values. */
function filterFace(label: string, chosen: string[]): string {
  return chosen.length
    ? `<span class="filter-text"><span class="filter-name">${esc(label)}</span><span class="filter-value">${esc(chosen.join(", "))}</span></span>${icon("arrow_down")}`
    : `<span class="filter-text">${esc(label)}</span>${icon("arrow_down")}`;
}

function chip(kind: IngredientKind, id: string): string {
  const name = ingredientNames.get(id) ?? "…";
  return `<span class="chip chip-${kind}" data-id="${esc(id)}">${esc(name)}
    <button type="button" class="chip-remove" aria-label="Remove ${esc(name)}">${icon("close")}</button></span>`;
}

// --- The page ------------------------------------------------------------------

export function mountSearch(root: HTMLElement, params: URLSearchParams): () => void {
  const f = readFilters(params);
  const ac = new AbortController(); // removes every listener when the page unmounts
  const on = <K extends keyof HTMLElementEventMap>(
    target: EventTarget, type: K, handler: (e: HTMLElementEventMap[K]) => void,
  ) => target.addEventListener(type, handler as EventListener, { signal: ac.signal });

  root.innerHTML = `
    <div class="search-page">
      <aside class="sidebar" aria-label="Recipe filters">
        <div class="sidebar-filters">
          <form class="searchbar" role="search">
            <input id="q" type="search" placeholder="Search recipes..." aria-label="Search recipe names"
                   value="${esc(f.q)}" autocomplete="off">
            <button type="submit" class="searchbar-button" aria-label="Search">${icon("search")}</button>
          </form>
          <div class="filter-list">
            ${TAG_BUTTONS.slice(0, 2).map(tagButton).join("")}
            <button type="button" class="tile filter-button" data-time aria-haspopup="true"></button>
            ${TAG_BUTTONS.slice(2).map(tagButton).join("")}
          </div>
          <div class="chips unit-chips" hidden></div>
          <div class="ingredient-filters">
            ${INGREDIENT_KINDS.map(({ kind, label, hint, icon: name }) => `
              <div class="ingredient-group ${kind}">
                <div class="ingredient-row">
                  <div class="tile ingredient-box" data-kind="${kind}">
                    <span class="ingredient-label"><span>${esc(label)}${hint ? ` <span class="label-hint">(${esc(hint)})</span>` : ""}</span>${name ? icon(name) : ""}</span>
                    <input class="ingredient-input" type="text" autocomplete="off" aria-label="${esc(label)}" placeholder="Type an ingredient…">
                    <ul class="suggestions" role="listbox" hidden></ul>
                  </div>
                  ${kind === "optional" ? `
                    <div class="n-of" title="How many of the optional ingredients a recipe must use">
                      <button type="button" class="step" data-step="1" aria-label="More">${icon("arrow_up")}</button>
                      <span class="n-of-value"></span>
                      <button type="button" class="step" data-step="-1" aria-label="Fewer">${icon("arrow_down")}</button>
                    </div>` : ""}
                </div>
                <div class="chips" data-kind="${kind}"></div>
              </div>`).join("")}
          </div>
        </div>
        <div class="sidebar-actions">
          <button type="button" class="button primary create-new" title="Start a new recipe">${icon("add")}<span>Create New</span></button>
        </div>
      </aside>
      <section class="results" aria-live="polite">
        <ul class="result-list"></ul>
        <p class="results-status muted"></p>
        <div class="sentinel"></div>
      </section>
    </div>`;

  const qInput = $<HTMLInputElement>("#q", root);
  const list = $<HTMLUListElement>(".result-list", root);
  const status = $<HTMLParagraphElement>(".results-status", root);
  const resultsPane = $<HTMLElement>(".results", root);
  const pop = createPopover(root, ac.signal);
  const popover = pop.el;
  on($(".searchbar", root), "submit", (e) => {
    e.preventDefault();
    applyQuery();
  });

  // --- Create New ----------------------------------------------------------------
  // Only the name is asked for; the new recipe opens and is filled in by editing it.

  const actions = $(".sidebar-actions", root);
  const createButton = $<HTMLButtonElement>(".create-new", root);
  on(createButton, "click", () => {
    const host = document.createElement("div");
    host.className = "create-recipe";
    actions.prepend(host);
    const form = openEditor({
      host,
      created: true,
      title: "New recipe",
      fields: input("name", "Name", qInput.value.trim(), "required"),
      onCancel: () => (createButton.hidden = false),
      async save(form) {
        const name = text(form, "name");
        if (!name) throw new EditError("Give the recipe a name");
        const recipe = await api.createRecipe(name);
        navigate(recipeHash(recipe.id));
      },
    });
    if (form) createButton.hidden = true;
  });

  // --- Search and paging -----------------------------------------------------

  let items: RecipeSummary[] = [];
  let total = 0;
  let loading: AbortController | null = null;
  let exhausted = false;

  function hasFilters() {
    return Boolean(
      f.q.trim() || f.tags.length || f.required.length || f.rejected.length || f.optional.length || f.times.length || f.units.length,
    );
  }

  function saveUrl() {
    replaceHash(searchHash(urlParams(f)));
  }

  async function loadPage(reset: boolean) {
    if (reset) {
      loading?.abort();
      loading = null;
      items = [];
      total = 0;
      exhausted = false;
    } else if (loading || exhausted) {
      return;
    }
    const controller = new AbortController();
    loading = controller;
    status.textContent = reset ? "Searching…" : "Loading more…";
    try {
      const page = await api.searchRecipes(apiParams(f, items.length), controller.signal);
      if (loading !== controller) return;
      if (reset) {
        list.innerHTML = "";
        resultsPane.scrollTop = 0;
      }
      items.push(...page.items);
      total = page.total;
      exhausted = items.length >= total || page.items.length === 0;
      list.insertAdjacentHTML("beforeend", page.items.map(resultRow).join(""));
      const plural = total === 1 ? "recipe" : "recipes";
      setHeaderInfo({ text: hasFilters() ? `${total} matching ${plural}` : `${total} ${plural} in collection` });
      status.textContent = total === 0 ? "No recipes match these filters." : "";
      loading = null;
      maybeLoadMore();
    } catch (err) {
      if (controller.signal.aborted) return;
      loading = null;
      if (reset) list.innerHTML = "";
      status.innerHTML = `<span class="error">Search failed: ${esc((err as Error).message)}</span>`;
    }
  }

  /** A filter changed: shuffle anew and start from the first page. */
  function search() {
    f.seed = newSeed();
    saveUrl();
    renderControls();
    void loadPage(true);
  }

  const sentinel = $(".sentinel", root);
  const observer = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) void loadPage(false);
  }, { root: resultsPane, rootMargin: "400px" });
  observer.observe(sentinel);

  function maybeLoadMore() {
    // The observer only fires on changes; check once after each page too.
    const pane = resultsPane.getBoundingClientRect();
    if (!exhausted && sentinel.getBoundingClientRect().top < pane.bottom + 400) void loadPage(false);
  }

  // --- Sidebar controls --------------------------------------------------------

  function tagsOf(category: string): Tag[] {
    return cachedTags()?.find((c) => c.name === category)?.tags ?? [];
  }

  function renderControls() {
    for (const b of TAG_BUTTONS) {
      const btn = $(`[data-tags="${b.key}"]`, root);
      const chosen = tagsOf(b.category).filter((t) => f.tags.includes(t.id)).map((t) => t.name);
      btn.classList.toggle("active", chosen.length > 0);
      btn.setAttribute("aria-pressed", String(chosen.length > 0));
      btn.innerHTML = filterFace(b.label, chosen);
      btn.title = chosen.length ? `${b.label}: ${chosen.join(", ")}` : `Filter by ${b.label.toLowerCase()}`;
    }
    const timeBtn = $("[data-time]", root);
    const times = TIME_RANGES.map(([v]) => v).filter((v) => f.times.includes(v))
      .concat(f.times.filter((t) => !TIME_RANGES.some(([v]) => v === t)));
    timeBtn.classList.toggle("active", times.length > 0);
    timeBtn.setAttribute("aria-pressed", String(times.length > 0));
    timeBtn.innerHTML = filterFace("Cook Time", times.map(timeLabel));
    timeBtn.title = times.length ? `Total time: ${times.map(timeLabel).join(" or ")}` : "Filter by total time";

    const unitChips = $(".unit-chips", root);
    unitChips.hidden = f.units.length === 0;
    unitChips.innerHTML = f.units.map((id) => {
      const name = cachedUnits()?.find((u) => u.id === id)?.name ?? "…";
      return `<span class="chip" data-unit="${esc(id)}">Unit: ${esc(name)}
        <button type="button" class="chip-remove" aria-label="Stop filtering by ${esc(name)}">${icon("close")}</button></span>`;
    }).join("");

    for (const { kind } of INGREDIENT_KINDS) {
      const ids = listOf(f, kind);
      const chips = $(`.chips[data-kind="${kind}"]`, root);
      chips.hidden = ids.length === 0;
      chips.innerHTML = ids.map((id) => chip(kind, id)).join("");
    }
    const N = f.optional.length;
    f.n = Math.min(f.n, N);
    const nOf = $(".n-of", root);
    nOf.classList.toggle("disabled", N === 0);
    $(".n-of-value", nOf).textContent = `${f.n}/${N}`;
  }

  // --- Popovers (tag checklists, cook time) -------------------------------------

  for (const b of TAG_BUTTONS) {
    on($(`[data-tags="${b.key}"]`, root), "click", (e) => {
      const btn = e.currentTarget as HTMLElement;
      const selected = new Set(f.tags);
      pop.toggle(btn, `
        <div class="popover-title">${esc(b.label)} <span class="muted">(any of)</span></div>
        <div class="popover-body" data-category="${esc(b.category)}">${
          cachedTags() ? tagChecklist(tagsOf(b.category), selected) : `<p class="muted">Loading…</p>`
        }</div>
        <button type="button" class="link popover-clear">Clear</button>`);
    });
  }

  on($("[data-time]", root), "click", (e) => {
    const btn = e.currentTarget as HTMLElement;
    const custom = f.times.filter((t) => !TIME_RANGES.some(([v]) => v === t));
    pop.toggle(btn, `
      <div class="popover-title">Total time <span class="muted">(any of)</span></div>
      <div class="popover-body" data-times>${[...TIME_RANGES, ...custom.map((t): [string, string] => [t, timeLabel(t)])].map(([v, label]) => `
        <label class="check"><input type="checkbox" name="time" value="${esc(v)}" ${f.times.includes(v) ? "checked" : ""}> ${esc(label)}</label>`).join("")}
      </div>
      <button type="button" class="link popover-clear">Clear</button>`);
  });

  on(popover, "change", (e) => {
    const input = e.target as HTMLInputElement;
    if (input.name === "time") {
      f.times = input.checked ? [...f.times, input.value] : f.times.filter((t) => t !== input.value);
    } else if (input.type === "checkbox") {
      f.tags = input.checked ? [...f.tags, input.value] : f.tags.filter((t) => t !== input.value);
    }
    search();
  });

  on(popover, "click", (e) => {
    if (!(e.target as HTMLElement).closest(".popover-clear")) return;
    popover.querySelectorAll<HTMLInputElement>("input[type=checkbox]").forEach((cb) => (cb.checked = false));
    if (popover.querySelector("[data-times]")) {
      f.times = [];
      search();
      return;
    }
    const category = popover.querySelector<HTMLElement>("[data-category]")?.dataset.category;
    const ids = new Set(tagsOf(category ?? "").map((t) => t.id));
    f.tags = f.tags.filter((t) => !ids.has(t));
    search();
  });

  on($(".unit-chips", root), "click", (e) => {
    const id = (e.target as HTMLElement).closest(".chip-remove")?.closest<HTMLElement>(".chip")?.dataset.unit;
    if (!id) return;
    f.units = f.units.filter((u) => u !== id);
    search();
  });

  // --- Text search ----------------------------------------------------------------

  function applyQuery() {
    if (f.q === qInput.value) return;
    f.q = qInput.value;
    search();
  }
  on(qInput, "input", debounce(applyQuery, 250));

  // --- Ingredient boxes -----------------------------------------------------------

  function addIngredient(kind: IngredientKind, ing: Ingredient) {
    ingredientNames.set(ing.id, ing.name);
    // An ingredient belongs to at most one of the three lists.
    f.required = f.required.filter((i) => i !== ing.id);
    f.rejected = f.rejected.filter((i) => i !== ing.id);
    f.optional = f.optional.filter((i) => i !== ing.id);
    listOf(f, kind).push(ing.id);
    if (kind === "optional" && f.n === 0) f.n = 1;
    search();
  }

  function removeIngredient(kind: IngredientKind, id: string) {
    const remaining = listOf(f, kind).filter((i) => i !== id);
    if (kind === "required") f.required = remaining;
    else if (kind === "rejected") f.rejected = remaining;
    else f.optional = remaining;
    search();
  }

  for (const { kind } of INGREDIENT_KINDS) {
    const box = $(`.ingredient-box[data-kind="${kind}"]`, root);
    const input = $<HTMLInputElement>(".ingredient-input", box);
    const menu = $<HTMLUListElement>(".suggestions", box);

    ingredientAutocomplete(input, menu, ac.signal, {
      onChoose(choice) {
        if (!("ingredient" in choice)) return;
        input.value = "";
        addIngredient(kind, choice.ingredient);
        input.focus();
      },
      onKey(e) {
        if (e.key === "Enter") {
          e.preventDefault();
        } else if (e.key === "Escape") {
          input.value = "";
        } else if (e.key === "Backspace" && !input.value) {
          const ids = listOf(f, kind);
          if (ids.length) removeIngredient(kind, ids[ids.length - 1]);
        }
      },
    });

    on(box, "click", (e) => {
      if (!(e.target as HTMLElement).closest(".suggestions")) input.focus();
    });
    on($(`.chips[data-kind="${kind}"]`, root), "click", (e) => {
      const id = (e.target as HTMLElement).closest(".chip-remove")?.closest<HTMLElement>(".chip")?.dataset.id;
      if (id) removeIngredient(kind, id);
    });
  }

  on($(".n-of", root), "click", (e) => {
    const step = (e.target as HTMLElement).closest<HTMLElement>("[data-step]")?.dataset.step;
    if (!step) return;
    const n = Math.max(0, Math.min(f.optional.length, f.n + Number(step)));
    if (n === f.n) return;
    f.n = n;
    search();
  });

  // --- Start -----------------------------------------------------------------------

  saveUrl(); // records the seed, so going back returns to this order
  renderControls();
  void loadPage(true);

  const unknown = [...f.required, ...f.rejected, ...f.optional].filter((id) => !ingredientNames.has(id));
  if (unknown.length) {
    api.ingredientsById(unknown)
      .then((found) => {
        for (const i of found) ingredientNames.set(i.id, i.name);
        if (!ac.signal.aborted) renderControls();
      })
      .catch(console.error);
  }
  if (f.units.length && !cachedUnits()) {
    loadUnits()
      .then(() => {
        if (!ac.signal.aborted) renderControls();
      })
      .catch(console.error);
  }
  if (!cachedTags()) {
    loadTags()
      .then(() => {
        if (!ac.signal.aborted) renderControls();
      })
      .catch(console.error);
  }

  return () => {
    ac.abort();
    closeEditor(false);
    loading?.abort();
    observer.disconnect();
    setHeaderInfo(null);
  };
}
