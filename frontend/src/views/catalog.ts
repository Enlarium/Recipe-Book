// The list tabs (interface/{categories,seasons,equipment,ingredients,units}):
// a sidebar with a name search, a sort row and Create New; on the right, one
// card per item with the number of recipes that use it.
//
// Clicking a card opens the recipe search filtered by that item. Right-click
// edits it in place (Shift+right-click keeps the browser menu). Cards can be
// ticked and deleted; on the Ingredients tab they can also be merged into one.
//
// Deleting only removes what nothing uses. An ingredient or tag that only
// archived recipes (or archived children) use is archived instead, so those
// recipes stay whole; anything in active use cannot be deleted. The server
// says which applies to each item (`removal`) and checks again on delete.
//
// Narrow screens (interface/*_mobile): the search box, then sort and New in one
// row over the list; Select shows the tick boxes, which a wide screen shows on hover.
//
// "Show archived" (`archived=1` in the URL; not on Units, which are never
// archived) lists the archived items instead, counted by archived recipes,
// where they can be restored. Create New with an archived item's name brings
// that item back rather than making a new one.
//
// The Files tab lists every stored file with the number of times recipes refer
// to it. Files are added on a recipe's page, so nothing is created or edited here;
// clicking a card opens the file, and its count lists the recipes.
//
// The whole list is loaded once and filtered and sorted here; `q`, `sort` and
// `dir` live in the URL so reloading or going back keeps them.

import { canEdit, editAttrs } from "../access";
import { api } from "../api";
import { $, debounce, esc } from "../dom";
import { closeEditor, EditError, field, openEditor, text } from "../editing";
import { setHeaderInfo } from "../header";
import { awaitsExtraction, fileDetail, fileName } from "../files";
import { icon, type IconName } from "../icons";
import { invalidateIngredients, invalidateTags, invalidateUnits } from "../lookups";
import { readSort, sortRow, wireSort, writeSort, type SortField } from "../sort";
import { type CatalogKind, listHash, recipeHash, replaceHash, searchHash } from "../router";
import { clickWord, editHintLower, revealTop } from "../touch";
import type {
  DeleteResult, FileReference, IngredientDetail, IngredientInput, Removal, RestoreResult, StoredFile, TagDetail, TagInput, UnitDetail, UnitInput,
} from "../types";
import { canView, openViewer } from "../viewer";
import { input, textarea } from "./recipe-edit";


interface Item {
  id: string;
  name: string;
  /** Recipes using it; on the Files tab, references to it. */
  recipe_count: number;
  removal: Removal;
  /** Set on what create answers when it brought back an archived item. */
  revived?: boolean;
}

/** What differs between the tabs. */
interface CatalogConfig<T extends Item, In> {
  /** "ingredient" / "ingredients", for labels and the header pill. */
  noun: [string, string];
  /** The active items, or (archived) the archived ones. */
  load(archived: boolean): Promise<T[]>;
  /** Text the search box matches, besides the name. */
  searchText?(item: T): string;
  /** Markup before the name: an icon, a badge, or nothing. */
  lead?(item: T): string;
  subtitle(item: T): string;
  /** The recipe search filtered to this item; absent on Files, whose cards open the file. */
  filter?(item: T): URLSearchParams;
  /** Files: what a card opens, and the dialog its count shows. */
  open?: { url(item: T): string; show(item: T): boolean; uses(item: T): void };
  /** Creating and editing; absent on Files. */
  editor?: {
    fields(item: T | null, all: T[]): string;
    read(form: HTMLFormElement, all: T[], item: T | null): In;
    /** Wire up the editor's fields; listeners should use `signal`. */
    setup?(form: HTMLFormElement, signal: AbortSignal): void;
    create(input: In): Promise<T>;
    update(id: string, input: In): Promise<unknown>;
  };
  /** What to know before deleting these, instead of "This cannot be undone". */
  deleteNote?(items: T[]): string;
  /** The Ingredients tab: select cards and merge them. */
  merge?(keepId: string, mergeIds: string[]): Promise<unknown>;
  /** Delete (or archive) the selected items; all or nothing. */
  remove(ids: string[]): Promise<DeleteResult>;
  /** Unarchive; absent on Units, which are never archived. */
  restore?(ids: string[]): Promise<RestoreResult>;
  /** Forget what other pages cached about these items (lookups.ts), after any change. */
  invalidate(): void;
}

// --- Shared field readers -------------------------------------------------------------

function requiredName(form: HTMLFormElement, name = "name", label = "Name"): string {
  const value = text(form, name);
  if (!value) throw new EditError(`${label} is required`);
  return value;
}

function plural(n: number, [one, many]: [string, string]): string {
  return `${n} ${n === 1 ? one : many}`;
}

// --- Ingredients ------------------------------------------------------------------------

// Other names: one row each, so a single alias can be fixed or removed.
function aliasRow(alias: string): string {
  return `<div class="alias-row">
    <input class="text-input" name="alias" value="${esc(alias)}" aria-label="Other name" autocomplete="off">
    <button type="button" class="icon-button small" data-remove-alias aria-label="Remove this name" title="Remove">${icon("close")}</button>
  </div>`;
}

function aliasFields(aliases: string[]): string {
  return `<fieldset class="alias-list">
    <legend class="field-label">Other names <span class="muted">(searching for any of them finds this ingredient)</span></legend>
    <div class="alias-rows">${aliases.map(aliasRow).join("")}</div>
    <button type="button" class="link-button" data-add-alias>${icon("add")}<span>Add another name</span></button>
  </fieldset>`;
}

function setupAliases(form: HTMLFormElement, signal: AbortSignal): void {
  const rows = form.querySelector<HTMLElement>(".alias-rows")!;
  form.addEventListener("click", (e) => {
    const target = e.target as HTMLElement;
    if (target.closest("[data-add-alias]")) {
      rows.insertAdjacentHTML("beforeend", aliasRow(""));
      rows.querySelector<HTMLInputElement>(".alias-row:last-child input")!.focus();
    } else if (target.closest("[data-remove-alias]")) {
      const row = target.closest<HTMLElement>(".alias-row")!;
      const next = row.nextElementSibling ?? row.previousElementSibling;
      row.remove();
      (next?.querySelector<HTMLElement>("input") ?? form.querySelector<HTMLElement>("[data-add-alias]"))?.focus();
    }
  }, { signal });
}

function readAliases(form: HTMLFormElement, name: string, all: IngredientDetail[], item: IngredientDetail | null): string[] {
  const out = new Map<string, string>();
  for (const el of form.querySelectorAll<HTMLInputElement>("input[name=alias]")) {
    const alias = el.value.trim();
    const key = alias.toLowerCase();
    if (!alias || key === name.toLowerCase() || out.has(key)) continue;
    const other = all.find((o) => o.id !== item?.id && (o.name.toLowerCase() === key || o.aliases.some((a) => a.toLowerCase() === key)));
    if (other) {
      throw new EditError(other.name.toLowerCase() === key
        ? `“${alias}” is already an ingredient. To combine the two, tick both on the list and merge them.`
        : `“${alias}” is already another name for ${other.name}`);
    }
    out.set(key, alias);
  }
  return [...out.values()];
}

const ingredients: CatalogConfig<IngredientDetail, IngredientInput> = {
  noun: ["ingredient", "ingredients"],
  load: (archived) => api.manageIngredients(archived),
  searchText: (i) => i.aliases.join(" "),
  subtitle: (i) =>
    [i.parent && `in ${i.parent}`, i.aliases.length && `also ${i.aliases.join(", ")}`, i.description]
      .filter(Boolean)
      .join(" · "),
  filter: (i) => new URLSearchParams({ ing: i.id }),
  editor: {
    fields: (i, all) => `
      ${input("name", "Name", i?.name)}
      <label class="field"><span class="field-label">Parent ingredient <span class="muted">(optional; searches for it include this one)</span></span>
        <input class="text-input" name="parent" list="parent-options" value="${esc(i?.parent ?? "")}" autocomplete="off"></label>
      <datalist id="parent-options">${all.filter((o) => o.id !== i?.id).map((o) => `<option value="${esc(o.name)}">`).join("")}</datalist>
      ${aliasFields(i?.aliases ?? [])}
      ${textarea("description", "Description", i?.description, 2)}`,
    setup: setupAliases,
    read(form, all, item) {
      const parentName = text(form, "parent");
      let parent_id: string | null = null;
      if (parentName) {
        const parent = all.find((o) => o.name.toLowerCase() === parentName.toLowerCase());
        if (!parent) throw new EditError(`There is no ingredient named “${parentName}”`);
        parent_id = parent.id;
      }
      const name = requiredName(form);
      return {
        name,
        description: text(form, "description"),
        parent_id,
        aliases: readAliases(form, name, all, item),
      };
    },
    create: api.createIngredient,
    update: api.updateIngredient,
  },
  merge: api.mergeIngredients,
  remove: api.deleteIngredients,
  restore: api.restoreIngredients,
  invalidate: invalidateIngredients,
};

// --- Units --------------------------------------------------------------------------------

const UNIT_TYPES = ["mass", "volume", "count", "length", "temperature", "other"];
const capitalize = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

const units: CatalogConfig<UnitDetail, UnitInput> = {
  noun: ["unit", "units"],
  load: () => api.manageUnits(),
  searchText: (u) => `${u.abbreviation} ${u.unit_type}`,
  lead: (u) => `<span class="unit-badge">${esc(u.abbreviation)}</span>`,
  subtitle: (u) => capitalize(u.unit_type),
  filter: (u) => new URLSearchParams({ unit: u.id }),
  editor: {
    fields: (u) => `
      <div class="field-row">
        ${input("name", "Name", u?.name)}
        ${input("abbreviation", "Abbreviation", u?.abbreviation)}
      </div>
      <label class="field"><span class="field-label">Type</span>
        <select class="text-input" name="unit_type">${UNIT_TYPES.map((t) =>
          `<option value="${t}" ${t === (u?.unit_type ?? "count") ? "selected" : ""}>${capitalize(t)}</option>`).join("")}
        </select></label>`,
    read: (form) => ({
      name: requiredName(form),
      abbreviation: requiredName(form, "abbreviation", "Abbreviation"),
      unit_type: field<HTMLSelectElement>(form, "unit_type").value,
    }),
    create: api.createUnit,
    update: api.updateUnit,
  },
  remove: api.deleteUnits,
  invalidate: invalidateUnits,
};

// --- Tags (seasons, categories, equipment) -------------------------------------------------

function tags(category: string, noun: [string, string], iconName: IconName): CatalogConfig<TagDetail, TagInput> {
  return {
    noun,
    load: (archived) => api.manageTags(category, archived),
    lead: () => `<span class="entity-icon">${icon(iconName)}</span>`,
    subtitle: (t) => t.description ?? "",
    filter: (t) => new URLSearchParams({ tag: t.id }),
    editor: {
      fields: (t, all) => `
        ${input("name", "Name", t?.name)}
        <label class="field"><span class="field-label">Belongs under <span class="muted">(optional; filtering by it includes this one)</span></span>
          <select class="text-input" name="parent">
            <option value="">—</option>
            ${all.filter((o) => o.id !== t?.id).map((o) =>
              `<option value="${esc(o.id)}" ${o.id === t?.parent_id ? "selected" : ""}>${esc(o.name)}</option>`).join("")}
          </select></label>
        ${textarea("description", "Description", t?.description, 2)}`,
      read: (form) => ({
        name: requiredName(form),
        description: text(form, "description"),
        parent_id: field<HTMLSelectElement>(form, "parent").value || null,
      }),
      create: (body) => api.createTag(category, body),
      update: api.updateTag,
    },
    remove: api.deleteTags,
    restore: api.restoreTags,
    invalidate: invalidateTags,
  };
}

// --- Files --------------------------------------------------------------------------------

type FileItem = StoredFile & Item;

const ROLES: Record<FileReference["role"], string> = { attachment: "attachment", origin: "origin", image: "display image" };

function showUses(f: FileItem): void {
  const byRecipe = new Map<string, FileReference[]>();
  for (const ref of f.references) byRecipe.set(ref.recipe_id, [...(byRecipe.get(ref.recipe_id) ?? []), ref]);
  const dialog = document.createElement("dialog");
  dialog.className = "uses-dialog";
  dialog.setAttribute("aria-labelledby", "uses-title");
  dialog.innerHTML = `
    <div class="uses-head">
      <div><h2 id="uses-title">Referencing recipes</h2><p class="muted">${esc(f.name)}</p></div>
      <button type="button" class="icon-button small" data-close aria-label="Close">${icon("close")}</button>
    </div>
    <ul>${[...byRecipe.values()].map((refs) => `
      <li><a class="tile" href="${esc(recipeHash(refs[0].recipe_id))}"><span>
        <span class="menu-label">${esc(refs[0].recipe)}${refs[0].is_archived ? ` <span class="archived-pill">Archived</span>` : ""}</span>
        <span class="menu-detail">${esc(capitalize(refs.map((ref) => ROLES[ref.role]).join(", ")))}</span></span>${icon("chevron_right")}</a></li>`).join("")}</ul>`;
  const close = () => dialog.close();
  dialog.addEventListener("close", () => {
    window.removeEventListener("hashchange", close);
    dialog.remove();
  });
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog || (e.target as HTMLElement).closest("[data-close]")) close();
  });
  window.addEventListener("hashchange", close); // a recipe was opened
  document.body.append(dialog);
  dialog.showModal();
}

const files: CatalogConfig<FileItem, never> = {
  noun: ["file", "files"],
  load: async () => (await api.manageFiles()).map((f) => ({ ...f, name: fileName(f), recipe_count: f.references.length })),
  searchText: (f) => f.description ?? "",
  lead: (f) => `<span class="entity-icon file-icon">${f.thumbnail_url
    ? `<img src="${esc(f.thumbnail_url)}" alt="" loading="lazy">` : icon("description")}</span>`,
  subtitle: fileDetail,
  open: {
    url: (f) => f.url,
    show(f) {
      if (!canView(f)) return false; // the link downloads it
      openViewer(f);
      return true;
    },
    uses: showUses,
  },
  deleteNote: (chosen) => {
    const waiting = chosen.filter(awaitsExtraction).length;
    return `${waiting ? `${waiting === 1 ? "One of these is an original" : `${waiting} of these are originals`} nobody has made a recipe from yet. ` : ""}`
      + "The files are erased from storage; only a backup that includes files can bring them back.";
  },
  remove: api.deleteFiles,
  invalidate: () => {},
};

// --- The page -------------------------------------------------------------------------------

export function mountCatalog(root: HTMLElement, kind: CatalogKind, params: URLSearchParams): () => void {
  switch (kind) {
    case "ingredients": return mount(root, kind, params, ingredients);
    case "units": return mount(root, kind, params, units);
    case "files": return mount(root, kind, params, files);
    case "seasons": return mount(root, kind, params, tags("Season", ["season", "seasons"], "calendar_month"));
    case "categories": return mount(root, kind, params, tags("Recipe category", ["category", "categories"], "restaurant"));
    case "equipment": return mount(root, kind, params, tags("Equipment", ["piece of equipment", "pieces of equipment"], "skillet"));
  }
}

function mount<T extends Item, In>(
  root: HTMLElement, kind: CatalogKind, params: URLSearchParams, cfg: CatalogConfig<T, In>,
): () => void {
  const ac = new AbortController();
  const on = <K extends keyof HTMLElementEventMap>(
    target: EventTarget, type: K, handler: (e: HTMLElementEventMap[K]) => void,
  ) => target.addEventListener(type, handler as EventListener, { signal: ac.signal });

  let q = params.get("q") ?? "";
  const sorts: SortField[] = [
    { value: "alpha", label: "Name" },
    { value: "count", label: cfg.open ? "References" : "Recipe count", descFirst: true },
  ];
  const sort = readSort(params, sorts);
  let archived = Boolean(cfg.restore) && params.get("archived") === "1";
  /** Files: show only those nothing uses. */
  let unused = Boolean(cfg.open) && params.get("unused") === "1";
  let items: T[] = [];
  const selected = new Set<string>();
  const [one, many] = cfg.noun;

  root.innerHTML = `
    <div class="search-page catalog-page selectable${cfg.editor ? "" : " no-create"}">
      <aside class="sidebar" aria-label="${esc(capitalize(many))} search and sort">
        <div class="sidebar-filters">
          <form class="searchbar" role="search">
            <input id="q" type="search" placeholder="Search by name..." aria-label="Search ${esc(many)} by name"
                   value="${esc(q)}" autocomplete="off">
            <button type="submit" class="searchbar-button" aria-label="Search">${icon("search")}</button>
          </form>
          ${sortRow(sorts, sort)}
          <p class="hint catalog-hint"></p>
          <div class="catalog-options">
            ${cfg.restore ? `<label class="check archived-toggle"><input type="checkbox" ${archived ? "checked" : ""}>
              <span>Show archived</span></label>` : ""}
            ${cfg.open ? `<label class="check unused-toggle"><input type="checkbox" ${unused ? "checked" : ""}>
              <span>Unreferenced only</span></label>` : ""}
            <button type="button" class="button small select-toggle" aria-pressed="false" ${editAttrs()}>${icon("check")}<span>Select</span></button>
          </div>
          <p class="hint catalog-note" role="status" hidden></p>
        </div>
        <div class="sidebar-actions">
          ${cfg.merge ? `<button type="button" class="button merge-button" hidden>${icon("merge")}<span></span></button>` : ""}
          ${cfg.restore ? `<button type="button" class="button restore-button" hidden>${icon("unarchive")}<span></span></button>` : ""}
          <button type="button" class="button danger delete-button" hidden>${icon("delete")}<span></span></button>
          <p class="hint catalog-note delete-reason" hidden></p>
          <button type="button" class="button primary create-new" ${editAttrs()}>${icon("add")}<span class="label-long">Create New</span><span class="label-short">New</span></button>
        </div>
      </aside>
      <section class="results">
        <ul class="result-list entity-list" aria-live="polite"></ul>
        <p class="results-status muted">Loading…</p>
      </section>
    </div>`;

  const qInput = $<HTMLInputElement>("#q", root);
  const list = $<HTMLUListElement>(".entity-list", root);
  const status = $<HTMLParagraphElement>(".results-status", root);
  const mergeButton = cfg.merge ? $<HTMLButtonElement>(".merge-button", root) : null;
  const deleteButton = $<HTMLButtonElement>(".delete-button", root);
  const restoreButton = cfg.restore ? $<HTMLButtonElement>(".restore-button", root) : null;
  const createButton = $<HTMLButtonElement>(".create-new", root);
  const note = $<HTMLParagraphElement>(".catalog-note", root);
  const page = $<HTMLElement>(".catalog-page", root);

  // --- Rendering ------------------------------------------------------------------------

  function visible(): T[] {
    const key = q.trim().toLowerCase();
    const shown = items.filter((i) => !(unused && i.recipe_count > 0)
      && (!key || `${i.name} ${cfg.searchText?.(i) ?? ""}`.toLowerCase().includes(key)));
    const byName = (a: T, b: T) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
    const sign = sort.desc ? -1 : 1;
    return shown.sort(sort.field === "count"
      ? (a, b) => sign * (a.recipe_count - b.recipe_count) || byName(a, b)
      : (a, b) => sign * byName(a, b));
  }

  /** The recipe search for an item: in the archived view, its archived recipes. */
  function recipesOf(item: T): string {
    const p = cfg.filter?.(item) ?? new URLSearchParams();
    if (archived) p.set("archived", "1");
    return searchHash(p);
  }

  function count(item: T): string {
    const text = (noun: [string, string]) => esc(plural(item.recipe_count, noun));
    if (!cfg.open) return `<span class="count-badge">${text(archived ? ["archived recipe", "archived recipes"] : ["recipe", "recipes"])}</span>`;
    return item.recipe_count
      ? `<button type="button" class="count-badge uses-button" aria-haspopup="dialog" title="Show the recipes">${text(["reference", "references"])}</button>`
      : `<span class="count-badge unused">Unreferenced</span>`;
  }

  function card(item: T): string {
    const sub = cfg.subtitle(item);
    const body = `${cfg.lead?.(item) ?? ""}
        <span class="entity-text">
          <span class="result-name">${esc(item.name)}</span>
          ${sub ? `<span class="entity-sub">${esc(sub)}</span>` : ""}
        </span>
        ${archived ? `<span class="archived-pill">Archived</span>` : ""}`;
    // A file's count is a button of its own, so there only the rest of the card is the link.
    return `<li class="entity" data-id="${esc(item.id)}">
      <label class="entity-select"${canEdit() ? ` title="Select"` : ""}>
        <input type="checkbox" value="${esc(item.id)}" ${selected.has(item.id) ? "checked" : ""} aria-label="Select ${esc(item.name)}" ${editAttrs()}></label>
      ${cfg.open
        ? `<div class="result entity-card"><a class="entity-link" href="${esc(cfg.open.url(item))}">${body}</a>${count(item)}</div>`
        : `<a class="result entity-card" href="${esc(recipesOf(item))}">${body}${count(item)}</a>`}
    </li>`;
  }

  function render() {
    closeEditor(false);
    const shown = visible();
    list.innerHTML = shown.map(card).join("");
    status.textContent = items.length === 0
      ? (archived ? `No archived ${many}.` : `No ${many} yet.`)
      : shown.length > 0 ? ""
      : `No ${archived ? "archived " : unused ? "unreferenced " : ""}${many}${q.trim() ? ` match “${q.trim()}”` : ""}.`;
    setHeaderInfo({ text: archived ? `${shown.length} archived ${shown.length === 1 ? one : many}` : plural(shown.length, cfg.noun) });
    renderMode();
    renderSelection();
  }

  /** What differs between the active and the archived view. */
  function renderMode() {
    page.classList.toggle("archived-view", archived);
    createButton.hidden = archived || !cfg.editor;
    const ticks = !canEdit() ? "" : archived ? "tick to restore or delete" : cfg.merge ? "tick to merge or delete" : "tick to delete";
    $(".catalog-hint", root).textContent = [
      ...(cfg.open ? [`${clickWord()} to open`, "its count lists the recipes"] : [`${clickWord()} to see its ${archived ? "archived " : ""}recipes`]),
      cfg.open && canEdit() ? "" : editHintLower(),
      ticks,
    ].filter(Boolean).join(" · ");
  }

  function renderSelection() {
    for (const id of [...selected]) if (!items.some((i) => i.id === id)) selected.delete(id);
    root.querySelector(".catalog-page")?.classList.toggle("selecting", selected.size > 0 || selectMode);
    if (mergeButton) {
      mergeButton.hidden = archived || selected.size < 2;
      $("span", mergeButton).textContent = `Merge selected (${selected.size})`;
    }
    if (restoreButton) {
      restoreButton.hidden = !archived || selected.size === 0;
      $("span", restoreButton).textContent = `Restore selected (${selected.size})`;
    }
    // Archived items are already archived: only an unused one can still go.
    const blocked = (i: T) => (archived ? i.removal !== "delete" : i.removal === null);
    const inUse = items.filter((i) => selected.has(i.id) && blocked(i)).map((i) => i.name);
    deleteButton.hidden = selected.size === 0;
    deleteButton.disabled = inUse.length > 0;
    deleteButton.title = inUse.length ? `Still in use, so it cannot be deleted: ${inUse.join(", ")}` : "";
    // Touch screens can't show the tooltip: the narrow layout prints it under the button.
    const reason = $<HTMLElement>(".delete-reason", root);
    reason.textContent = deleteButton.title;
    reason.hidden = !deleteButton.title;
    $("span", deleteButton).textContent = `Delete selected (${selected.size})`;
  }

  /** Narrow screens: tick boxes shown (there is no hover to reveal them). */
  let selectMode = false;
  const selectToggle = $<HTMLButtonElement>(".select-toggle", root);
  on(selectToggle, "click", () => {
    selectMode = !selectMode;
    if (!selectMode) {
      selected.clear();
      list.querySelectorAll<HTMLInputElement>(".entity-select input").forEach((b) => (b.checked = false));
    }
    selectToggle.setAttribute("aria-pressed", String(selectMode));
    $("span", selectToggle).textContent = selectMode ? "Done" : "Select";
    renderSelection();
  });

  /** Show a new editor at the top of the list. */
  function toListTop() {
    const results = root.querySelector<HTMLElement>(".results")!;
    results.scrollTop = 0;
    revealTop(results);
  }

  function saveUrl() {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    writeSort(p, sorts, sort);
    if (archived) p.set("archived", "1");
    if (unused) p.set("unused", "1");
    replaceHash(listHash(kind, p));
  }

  async function load() {
    try {
      const showing = archived;
      const loaded = await cfg.load(showing);
      if (showing !== archived) return; // the view changed while loading
      items = loaded;
      if (!ac.signal.aborted) render();
    } catch (err) {
      if (ac.signal.aborted) return;
      status.innerHTML = `<span class="error">Could not load the ${esc(many)}: ${esc((err as Error).message)}</span>`;
    }
  }

  // --- Search and sort -------------------------------------------------------------------

  on($(".searchbar", root), "submit", (e) => e.preventDefault());
  on(qInput, "input", debounce(() => {
    if (q === qInput.value) return;
    q = qInput.value;
    saveUrl();
    render();
  }, 120));

  wireSort(root, sorts, sort, () => {
    saveUrl();
    render();
  }, ac.signal);

  // --- Editing ---------------------------------------------------------------------------

  /** Flash a short message under the sidebar controls. */
  let noteTimer = 0;
  function showNote(message: string) {
    note.textContent = message;
    note.hidden = false;
    window.clearTimeout(noteTimer);
    noteTimer = window.setTimeout(() => (note.hidden = true), 6000);
  }

  async function edit(item: T | null, host: HTMLElement) {
    const editor = cfg.editor;
    if (!editor) return;
    // In the archived view, parents and names may also be active items.
    let all = items;
    if (archived) {
      try {
        all = [...items, ...(await cfg.load(false))];
      } catch (err) {
        showNote(`Could not load the ${many}: ${(err as Error).message}`);
        return;
      }
    }
    openEditor({
      host,
      created: item === null,
      title: item ? `Edit ${item.name}` : `New ${one}`,
      fields: editor.fields(item, all),
      setup: editor.setup,
      async save(form) {
        const body = editor.read(form, all, item);
        if (item) await editor.update(item.id, body);
        else {
          const made = await editor.create(body);
          if (made.revived) showNote(`Restored the archived “${made.name}”.`);
        }
        cfg.invalidate();
        await load(); // counts and parents may have changed elsewhere in the list
      },
    });
  }

  if (cfg.open) {
    const open = cfg.open;
    on(list, "click", (e) => {
      const target = e.target as HTMLElement;
      const item = items.find((i) => i.id === target.closest<HTMLElement>("li.entity")?.dataset.id);
      if (!item) return;
      const uses = target.closest<HTMLElement>(".uses-button");
      if (uses) open.uses(item);
      else if (target.closest(".entity-link") && !(e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) && open.show(item)) e.preventDefault();
    });
    on($(".unused-toggle input", root), "change", (e) => {
      unused = (e.target as HTMLInputElement).checked;
      saveUrl();
      render();
    });
  }

  on(list, "contextmenu", (e) => {
    if (!cfg.editor || !canEdit()) return;
    const target = e.target as HTMLElement;
    if (e.shiftKey || target.closest(".editor")) return;
    const li = target.closest<HTMLElement>("li.entity");
    const item = items.find((i) => i.id === li?.dataset.id);
    if (!li || !item) return;
    e.preventDefault();
    void edit(item, li);
  });

  on(createButton, "click", () => {
    const host = document.createElement("li");
    host.className = "entity new";
    list.prepend(host);
    toListTop();
    void edit(null, host);
  });

  // --- Selecting, deleting, and merging (Ingredients) -----------------------------------

  on(list, "change", (e) => {
    const box = e.target as HTMLInputElement;
    if (!box.closest(".entity-select")) return;
    if (box.checked) selected.add(box.value);
    else selected.delete(box.value);
    renderSelection();
  });

  if (mergeButton && cfg.merge) {
    const merge = cfg.merge;
    on(mergeButton, "click", () => {
      const chosen = items.filter((i) => selected.has(i.id));
      if (chosen.length < 2) return;
      const keep = [...chosen].sort((a, b) => b.recipe_count - a.recipe_count)[0];
      const host = document.createElement("li");
      host.className = "entity new";
      list.prepend(host);
      toListTop();
      openEditor({
        host,
        created: true,
        title: `Merge ${chosen.length} ${many}`,
        fields: `
          <fieldset class="choice-group merge-choices">
            <legend>Keep</legend>
            ${chosen.map((i) => `<label class="check"><input type="radio" name="keep" value="${esc(i.id)}"
              ${i === keep ? "checked" : ""}> <span>${esc(i.name)} <span class="muted">· ${esc(plural(i.recipe_count, ["recipe", "recipes"]))}</span></span></label>`).join("")}
          </fieldset>
          <p class="field-help muted">The other names become aliases of the one you keep, and every recipe using them is updated. This cannot be undone.</p>`,
        async save(form) {
          const keepId = form.querySelector<HTMLInputElement>("input[name=keep]:checked")?.value;
          if (!keepId) throw new EditError("Choose the ingredient to keep");
          await merge(keepId, chosen.map((i) => i.id).filter((id) => id !== keepId));
          cfg.invalidate();
          selected.clear();
          await load();
        },
      });
    });
  }

  on(deleteButton, "click", () => {
    const chosen = items.filter((i) => selected.has(i.id));
    if (chosen.length === 0 || chosen.some((i) => (archived ? i.removal !== "delete" : i.removal === null))) return;
    const toArchive = chosen.filter((i) => !archived && i.removal === "archive");
    const host = document.createElement("li");
    host.className = "entity new";
    list.prepend(host);
    toListTop();
    openEditor({
      host,
      created: true,
      title: `Delete ${plural(chosen.length, cfg.noun)}?`,
      fields: `
        <ul class="delete-list">${chosen.map((i) => `<li>${esc(i.name)}${toArchive.includes(i)
          ? ` <span class="muted">· archived instead</span>` : ""}</li>`).join("")}</ul>
        ${toArchive.length ? `<p class="field-help muted">Only archived recipes use the ones marked “archived instead”: they leave
          this list, and those recipes keep them.</p>` : ""}
        <p class="field-help muted">${esc(cfg.deleteNote?.(chosen) ?? "This cannot be undone.")}</p>`,
      submit: { label: "Delete", icon: "delete", danger: true },
      async save() {
        await cfg.remove(chosen.map((i) => i.id));
        cfg.invalidate();
        selected.clear();
        await load();
      },
    });
  });

  // --- Archived items ----------------------------------------------------------------

  const toggle = root.querySelector<HTMLInputElement>(".archived-toggle input");
  if (toggle) {
    on(toggle, "change", () => {
      archived = toggle.checked;
      closeEditor(false);
      selected.clear();
      items = [];
      list.innerHTML = "";
      status.textContent = "Loading…";
      renderMode();
      renderSelection();
      saveUrl();
      void load();
    });
  }

  if (restoreButton && cfg.restore) {
    const restore = cfg.restore;
    on(restoreButton, "click", async () => {
      const ids = items.filter((i) => selected.has(i.id)).map((i) => i.id);
      if (!ids.length) return;
      restoreButton.disabled = true;
      try {
        const { restored } = await restore(ids);
        cfg.invalidate();
        selected.clear();
        showNote(`Restored ${plural(restored, cfg.noun)}.`);
        await load();
      } catch (err) {
        showNote(`Could not restore: ${(err as Error).message}`);
      } finally {
        restoreButton.disabled = false;
      }
    });
  }

  // --- Start -----------------------------------------------------------------------------

  saveUrl();
  renderMode();
  setHeaderInfo({ text: `Loading ${archived ? "archived " : ""}${many}…` });
  void load();

  return () => {
    ac.abort();
    closeEditor(false);
    setHeaderInfo(null);
  };
}
