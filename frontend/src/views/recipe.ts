// Recipe page (recipe_detail.html): ingredients of one configuration on the
// left (click one to check it off), name, description and instructions on the
// right, and a footer with the source files and the configuration selector.
// Narrow screens (recipe_detail_mobile.html) stack them in one column: name,
// photo, ingredients, instructions, with the footer kept at the bottom. A window
// wide enough for it shows the photo to the right of the instructions.
// #/recipe/<id>?config=<id>
//
// Editing: right-click a section or a row to edit it in place (Shift+right-click
// keeps the browser's menu); click the empty space of a list to add an entry.
// Every save answers with the whole recipe, and the page re-renders from it.
// Files are handled in the Source List menu; those changes redraw only the photo
// and the button, so an upload that finishes late can't disturb an open editor.

import { canEdit, editAttrs, LOCKED_HINT } from "../access";
import { api, HttpError } from "../api";
import { $, esc, minutes, quantity, stars, tagChips, totalSeconds } from "../dom";
import { claimEditor, closeEditor, EditError, errorMessage, openEditor, type EditorOptions } from "../editing";
import { fileName, isDisplayImage, uploadTo } from "../files";
import { setHeaderInfo } from "../header";
import { icon, type IconName } from "../icons";
import { invalidateIngredients, invalidateTags, loadTags, loadUnits } from "../lookups";
import { createPopover } from "../popover";
import { recipeHash, replaceHash } from "../router";
import { clickWord, editHint } from "../touch";
import { canView, openViewer } from "../viewer";
import type { Configuration, IngredientLine, RecipeDetail, Source, StoredFile } from "../types";
import * as edit from "./recipe-edit";
import { printSheet } from "./recipe-print";
import { configLabel, lineNotes, optionName, servingsText } from "./recipe-text";

function ingredientRow(line: IngredientLine, index: number, checked: boolean): string {
  const name = optionName(line);
  return `<li data-edit="line" data-index="${index}"><button type="button" class="ingredient" aria-pressed="${checked}">
    <span class="ing-text">
      <span class="ing-name">${esc(name)}</span>
      ${lineNotes(line).map((s) => `<span class="ing-note">${esc(s)}</span>`).join("")}
    </span>
    <span class="ing-amount">
      <span class="ing-qty">${esc(quantity(line.quantity))}</span>
      <span class="ing-unit">${esc(line.unit ?? "")}</span>
    </span>
  </button></li>`;
}

/** 55 → "55m", 135 → "2h 15m", 120 → "2h". */
function shortMinutes(seconds: number): string {
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m}m`;
  return m % 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m / 60}h`;
}

function sourceRow(s: Source, chosenImage: string | null): string {
  const label = fileName(s);
  const detail = [s.source_type, s.filename ? s.description : null].filter(Boolean).join(": ");
  const action = (name: string, iconName: IconName, text: string, title = "") =>
    `<button type="button" class="link-button" data-file-action="${name}" ${editAttrs(title)}>${icon(iconName)}<span>${text}</span></button>`;
  return `<div class="source-row" data-file="${esc(s.id)}"><a class="menu-item" href="${esc(s.url)}" target="_blank" rel="noopener" data-source="${esc(s.id)}">
    ${icon(isDisplayImage(s) ? "image" : "description")}<span><span class="menu-label">${esc(label)}${
      s.is_origin ? ` <span class="role-badge">Origin</span>` : ""}${
      s.is_image ? ` <span class="role-badge">Display image</span>` : ""}</span>${
      detail ? `<span class="menu-detail">${esc(detail)}</span>` : ""}</span>
  </a>
  <div class="source-actions">
    ${action("origin", "menu_book", s.is_origin ? "Not the origin" : "Set as origin", "The origin is the document the recipe came from")}
    ${isDisplayImage(s) ? action("image", "image", s.id === chosenImage ? "Not the display image" : "Use as display image") : ""}
    ${action("remove", "link_off", "Remove from recipe", "The file itself is kept: see the Files tab")}
  </div></div>`;
}

function pickConfiguration(r: RecipeDetail, wanted: string | null | undefined): Configuration | undefined {
  return (
    r.configurations.find((c) => c.id === wanted) ??
    r.configurations.find((c) => c.is_default) ??
    r.configurations[0]
  );
}

/** The row that adds an entry. An empty list gives `empty` too: why there is nothing above it. */
function listAdd(text: string, empty = ""): string {
  const label = !empty ? text : canEdit() ? `${empty} ${clickWord()} to ${text.charAt(0).toLowerCase()}${text.slice(1)}.` : empty;
  return `<li class="list-add"${canEdit() ? "" : ` aria-disabled="true" title="${LOCKED_HINT}"`}>${icon("add")}<span>${esc(label)}</span></li>`;
}

function instructionList(steps: string[]): string {
  return `<ol class="instructions" data-list="steps">${steps
    .map((s, i) => `<li class="editable" data-edit="step" data-index="${i}"><h3 class="step-number">Step ${i + 1}</h3><p>${esc(s)}</p></li>`)
    .join("")}${listAdd("Add a step", steps.length ? "" : "No instructions recorded.")}</ol>`;
}

export function mountRecipe(root: HTMLElement, id: string, params: URLSearchParams): () => void {
  const EDIT_HINT = editHint();
  const ac = new AbortController();
  const signal = ac.signal;
  root.innerHTML = `<div class="recipe-page loading"><p class="muted center">Loading…</p></div>`;

  let r: RecipeDetail;
  let config: Configuration | undefined;
  /** Checked-off ingredient rows, per configuration. */
  const checked = new Map<string, Set<number>>();
  const pop = createPopover(root, signal);
  const pill = $("#header-info");
  /** What goes on paper instead of the page; made when printing starts. */
  const sheet = document.createElement("article");
  sheet.className = "print-sheet";
  /** What the Source List button says while files are being uploaded. */
  let uploading: string | null = null;

  api.recipe(id).then(
    (recipe) => {
      if (signal.aborted) return;
      r = recipe;
      config = pickConfiguration(r, params.get("config"));
      render();
      wire();
    },
    (err) => {
      if (signal.aborted) return;
      const msg = err instanceof HttpError && err.status === 404
        ? "This recipe doesn't exist."
        : `Could not load the recipe: ${(err as Error).message}`;
      root.innerHTML = `<div class="recipe-page"><p class="error center">${esc(msg)}</p></div>`;
    },
  );

  function showHeader() {
    const breakdown = [
      ["Prep", r.preparation_time_seconds],
      ["Cook", r.cooking_time_seconds],
      ["Rest", r.resting_time_seconds],
    ]
      .filter(([, s]) => s != null)
      .map(([label, s]) => `${label} ${minutes(s as number)}`)
      .join(" · ");
    const text = [stars(r.rating), minutes(totalSeconds(r)), servingsText(config)].filter(Boolean).join(" · ");
    const total = totalSeconds(r);
    const short = [
      r.rating && `${r.rating}★`,
      total != null && shortMinutes(total),
      config?.servings != null && `${quantity(config.servings)} srv`,
    ].filter(Boolean).join(" · ");
    setHeaderInfo({
      text: [r.is_archived && "Archived", text || "No rating or times"].filter(Boolean).join(" · "),
      short: [r.is_archived && "Archived", short || "No times"].filter(Boolean).join(" · "),
      icon: "schedule",
      tone: "accent",
      title: [breakdown, `${EDIT_HINT} the rating and times`].filter(Boolean).join("\n"),
    });
  }

  function showConfigRows() {
    const list = $(".ingredient-list", root);
    const done = config ? checked.get(config.id) : undefined;
    list.innerHTML = (config?.ingredients ?? []).map((line, i) => ingredientRow(line, i, done?.has(i) ?? false)).join("")
      + (config
        ? listAdd("Add an ingredient", config.ingredients.length ? "" : "No ingredients recorded.")
        : listAdd("Add a configuration", "No configuration yet."));
    const desc = $(".config-desc", root);
    desc.textContent = config?.description ?? "";
    desc.hidden = !config?.description;
    $(".config-name", root).textContent = config ? configLabel(config) : "No configuration";
    showHeader();
  }

  function render() {
    closeEditor(false);
    pop.close();
    document.title = `${r.name} · Recipe Book`;
    const scroll = [".ingredients-pane", ".recipe-body"].map((s) => root.querySelector(s)?.scrollTop ?? 0);
    const pageScroll = window.scrollY; // the narrow layout scrolls the document
    root.innerHTML = `
      <div class="recipe-page">
        <aside class="ingredients-pane" aria-label="Ingredients">
          <div class="pane-heading">
            <h2>Ingredients</h2>
            <span class="hint">${clickWord()} to check off<br>${EDIT_HINT}</span>
          </div>
          <ul class="ingredient-list" data-list="lines"></ul>
        </aside>
        <article class="recipe-main">
          <header class="recipe-header editable" data-edit="header" title="${EDIT_HINT}">
            <h1 class="recipe-name">${esc(r.name)}${r.is_archived ? ` <span class="archived-pill">Archived</span>` : ""}</h1>
            ${r.description ? `<p class="recipe-desc">${esc(r.description)}</p>` : ""}
          </header>
          <div class="recipe-body">
            <section class="recipe-section" aria-label="Instructions">
              <h2 class="section-title">Instructions</h2>
              <p class="config-desc" hidden></p>
              ${instructionList(r.instructions)}
            </section>
            <section class="recipe-section editable" data-edit="notes" title="${EDIT_HINT}">
              <h2 class="section-title">Notes</h2>
              ${r.notes ? `<p class="recipe-notes">${esc(r.notes)}</p>` : `<p class="muted">No notes. ${EDIT_HINT}.</p>`}
            </section>
            <div class="recipe-tags editable" data-edit="tags" title="${EDIT_HINT}">
              ${r.tags.length ? tagChips(r.tags) : `<span class="muted">No tags. ${EDIT_HINT}.</span>`}
            </div>
          </div>
          <footer class="recipe-footer">
            <button type="button" class="button sources-button" aria-haspopup="true">
              ${icon("menu_book", "icon-secondary")}<span></span>
            </button>
            <button type="button" class="button config-button" aria-haspopup="true" data-edit="config"
                 title="Choose a configuration · ${EDIT_HINT}">
              ${icon("tune", "icon-tertiary")}<span class="config-name"></span>
            </button>
            <button type="button" class="button print-button" aria-label="Print" title="Print this recipe with the configuration shown">
              ${icon("print")}<span class="print-label">Print</span>
            </button>
            <button type="button" class="button archive-button" aria-label="${r.is_archived ? "Restore" : "Archive"}"
                    ${editAttrs(r.is_archived ? "Bring it back into search" : "Hide it from search; Show archived still finds it")}>
              ${icon(r.is_archived ? "unarchive" : "archive")}<span class="archive-label">${r.is_archived ? "Restore" : "Archive"}</span>
            </button>
          </footer>
        </article>
      </div>`;
    root.append(pop.el);
    showFiles();
    showConfigRows();
    [".ingredients-pane", ".recipe-body"].forEach((s, i) => (root.querySelector(s)!.scrollTop = scroll[i]));
    window.scrollTo(0, pageScroll);
  }

  /** The photo and the Source List button, which file changes redraw on their own. */
  function showFiles() {
    const button = $<HTMLButtonElement>(".sources-button", root);
    button.disabled = uploading !== null;
    $("span", button).textContent = uploading ?? `Source List (${r.sources.length})`;
    root.querySelector(".recipe-hero")?.remove();
    if (!r.image_url || !r.full_image_url) return;
    // The wide layout shows it large, so it loads the full file; see .recipe-hero in styles.css.
    $(".recipe-header", root).insertAdjacentHTML("afterend", `
      <div class="recipe-hero" role="img" aria-label="Photo of ${esc(r.name)}"><picture>
        <source media="(min-width: 1200px)" srcset="${esc(r.full_image_url)}">
        <img src="${esc(r.image_url)}" alt="" loading="lazy">
      </picture></div>`);
    const hero = $(".recipe-hero", root);
    // A file missing from storage leaves the plain background, not a broken frame.
    $("img", hero).addEventListener("error", () => hero.remove());
  }

  /** Show the recipe a save answered with; `configId` picks the configuration to show. */
  function apply(next: RecipeDetail, configId: string | null = config?.id ?? null) {
    r = next;
    config = pickConfiguration(r, configId);
    const p = new URLSearchParams(params);
    if (config) p.set("config", config.id);
    else p.delete("config");
    replaceHash(recipeHash(r.id, p));
    render();
  }

  /** Archive an active recipe (after asking), or restore an archived one. */
  async function toggleArchived(button: HTMLButtonElement) {
    const archive = !r.is_archived;
    if (archive && !window.confirm(`Archive “${r.name}”? It will be hidden from search; you can restore it from Show archived.`)) return;
    button.disabled = true;
    try {
      apply(await api.patchRecipe(r.id, { is_archived: archive }));
      invalidateTags(); // restoring may bring back archived tags and ingredients
      invalidateIngredients();
    } catch (err) {
      button.disabled = false;
      window.alert(`Could not ${archive ? "archive" : "restore"} the recipe: ${(err as Error).message}`);
    }
  }

  function selectConfig(configId: string) {
    config = r.configurations.find((c) => c.id === configId) ?? config;
    const p = new URLSearchParams(params);
    if (config) p.set("config", config.id);
    replaceHash(recipeHash(r.id, p));
    pop.close();
    closeEditor();
    showConfigRows();
  }

  // --- Editors ---------------------------------------------------------------------------

  /** A panel floating next to `anchor`, for editors of things that live in a bar. */
  function floating(anchor: HTMLElement, placement: "below" | "above", options: Omit<EditorOptions, "host" | "created">) {
    if (!claimEditor()) return;
    pop.close();
    const host = document.createElement("div");
    host.className = "editor-float";
    root.append(host);
    if (!openEditor({ ...options, host, created: true })) return;
    const a = anchor.getBoundingClientRect();
    const margin = 12;
    host.style.left = `${Math.max(margin, Math.min(a.left, window.innerWidth - host.offsetWidth - margin))}px`;
    if (placement === "below") {
      host.style.top = `${a.bottom + 6}px`;
      host.style.maxHeight = `${window.innerHeight - a.bottom - 6 - margin}px`;
    } else {
      host.style.bottom = `${window.innerHeight - a.top + 6}px`;
      host.style.maxHeight = `${a.top - 6 - margin}px`;
    }
  }

  function editHeader(host: HTMLElement) {
    openEditor({
      host,
      fields: edit.headerFields(r),
      save: async (form) => apply(await api.patchRecipe(r.id, edit.readHeader(form))),
    });
  }

  function editNotes(host: HTMLElement) {
    openEditor({
      host,
      fields: edit.notesFields(r),
      save: async (form) => apply(await api.patchRecipe(r.id, edit.readNotes(form))),
    });
  }

  async function editTags(host: HTMLElement) {
    if (!claimEditor()) return;
    let categories;
    try {
      categories = await loadTags();
    } catch (err) {
      return alert(errorMessage(err));
    }
    if (signal.aborted || !host.isConnected) return;
    openEditor({
      host,
      title: "Tags",
      fields: edit.tagFields(r),
      setup: (form, s) => edit.setupTags(form, categories, r, s),
      save: async (form) => {
        const patch = edit.readTags(form);
        const saved = await api.patchRecipe(r.id, patch);
        if (patch.new_tags) invalidateTags();
        apply(saved);
      },
    });
  }

  function editMeta() {
    floating(pill, "below", {
      title: "Rating and times",
      fields: edit.metaFields(r),
      save: async (form) => apply(await api.patchRecipe(r.id, edit.readMeta(form))),
    });
  }

  /** Edit step `index`, or a new step when `index` is null. */
  function editStep(host: HTMLElement, index: number | null) {
    const created = index === null;
    openEditor({
      host,
      created,
      fields: edit.stepFields(created ? "" : r.instructions[index], (index ?? r.instructions.length) + 1),
      extraActions: edit.moveButtons,
      setup: (form, s) => edit.setupMove(form, host, s),
      save: async (form) => {
        const step = edit.readStep(form);
        const steps = [...r.instructions];
        if (index !== null) steps.splice(index, 1);
        steps.splice(edit.rowsOf(host.parentElement!).indexOf(host), 0, step);
        apply(await api.putInstructions(r.id, steps));
      },
      remove: created ? undefined : {
        label: "Delete step",
        run: async () => apply(await api.putInstructions(r.id, r.instructions.filter((_, i) => i !== index))),
      },
    });
  }

  function addStep() {
    if (!claimEditor()) return;
    const list = $(".instructions", root);
    const host = document.createElement("li");
    host.className = "editable";
    list.querySelector(".list-add")!.before(host);
    editStep(host, null);
  }

  /** Edit ingredient line `index` of the shown configuration, or a new line when null. */
  async function editLine(host: HTMLElement, index: number | null) {
    const c = config;
    if (!c) return;
    const created = index === null;
    if (!claimEditor()) {
      if (created) host.remove();
      return;
    }
    let units;
    try {
      units = await loadUnits();
    } catch (err) {
      if (created) host.remove();
      return alert(errorMessage(err));
    }
    if (signal.aborted || !host.isConnected || config !== c) return;
    const lines = c.ingredients.map(edit.lineInput);
    const save = async (replacement: typeof lines) => {
      const next = await api.putConfiguration(r.id, c.id, { ...edit.configurationInput(c), ingredients: replacement });
      checked.delete(c.id); // the row numbers have changed
      apply(next, c.id);
    };
    openEditor({
      host,
      created,
      fields: edit.lineFields(created ? null : c.ingredients[index], units),
      extraActions: edit.moveButtons,
      setup: (form, s) => {
        edit.setupLine(form, units, s);
        edit.setupMove(form, host, s);
      },
      save: async (form) => {
        const line = edit.readLine(form);
        const next = [...lines];
        if (index !== null) next.splice(index, 1);
        next.splice(edit.rowsOf(host.parentElement!).indexOf(host), 0, line);
        await save(next);
      },
      remove: created ? undefined : {
        label: "Delete",
        run: () => save(lines.filter((_, i) => i !== index)),
      },
    });
  }

  function addLine() {
    if (!config) return addConfig();
    if (!claimEditor()) return;
    const host = document.createElement("li");
    $(".ingredient-list", root).querySelector(".list-add")!.before(host);
    void editLine(host, null);
  }

  function editConfig(configId: string | undefined) {
    const c = r.configurations.find((x) => x.id === configId);
    if (!c) return addConfig();
    const only = r.configurations.length < 2;
    floating($(".config-button", root), "above", {
      title: "Configuration",
      fields: edit.configFields(c),
      save: async (form) => apply(await api.putConfiguration(r.id, c.id, edit.readConfig(form)), c.id),
      remove: {
        label: "Delete",
        confirm: `Delete the configuration “${c.name}” and its ingredient list?`,
        run: async () => {
          if (only) throw new EditError("A recipe needs at least one configuration");
          apply(await api.deleteConfiguration(r.id, c.id), c.id === config?.id ? null : config?.id);
        },
      },
    });
  }

  function addConfig() {
    const current = config;
    floating($(".config-button", root), "above", {
      title: "New configuration",
      fields: edit.newConfigFields(current),
      save: async (form) => {
        const before = new Set(r.configurations.map((c) => c.id));
        const next = await api.addConfiguration(r.id, edit.readNewConfig(form, current));
        apply(next, next.configurations.find((c) => !before.has(c.id))?.id ?? null);
      },
    });
  }

  function configMenu() {
    pop.toggle($(".config-button", root), `
      <div class="popover-title">Configuration</div>
      <div class="menu" role="radiogroup" data-list="configs">${r.configurations.map((c) => `
        <label class="check" data-edit="config" data-id="${esc(c.id)}" title="${EDIT_HINT}">
          <input type="radio" name="config" value="${esc(c.id)}" ${c.id === config?.id ? "checked" : ""}>
          <span><span class="menu-label">${esc(configLabel(c))}${c.is_default ? ` <span class="muted">(default)</span>` : ""}</span>${
            c.description ? `<span class="menu-detail">${esc(c.description)}</span>` : ""}</span>
        </label>`).join("")}
        <div class="menu-item list-add"${canEdit() ? "" : ` aria-disabled="true" title="${LOCKED_HINT}"`}>${icon("add")}<span>New configuration…</span></div>
      </div>`, "above");
  }

  // --- Files ---------------------------------------------------------------------------------

  function sourcesMenu() {
    pop.toggle($(".sources-button", root), `
      <div class="popover-title">Source files</div>
      ${r.sources.length ? r.sources.map((s) => sourceRow(s, r.image_id)).join("") : `<p class="muted">No files yet.</p>`}
      <div class="menu source-add">
        <button type="button" class="menu-item" data-file-action="upload" ${editAttrs()}>${icon("upload")}<span>Upload files…</span></button>
        <button type="button" class="menu-item" data-file-action="link" ${editAttrs()}>${icon("link")}<span>Link a stored file…</span></button>
      </div>`, "above");
  }

  function applyFiles(next: RecipeDetail) {
    r = next;
    showFiles();
  }

  /** Replacing an origin loses which file it was, so ask first. */
  function mayReplaceOrigin(assetId: string): boolean {
    const origin = r.sources.find((s) => s.is_origin);
    return !origin || origin.id === assetId
      || window.confirm(`“${fileName(origin)}” is this recipe's origin now. Replace it?`);
  }

  async function changeFile(action: string, source: Source) {
    let change: () => Promise<RecipeDetail>;
    if (action === "origin") {
      if (!source.is_origin && !mayReplaceOrigin(source.id)) return;
      change = () => api.patchRecipe(r.id, { source_id: source.is_origin ? null : source.id });
    } else if (action === "image") {
      change = () => api.patchRecipe(r.id, { image_id: source.id === r.image_id ? null : source.id });
    } else {
      if (!window.confirm(`Remove “${fileName(source)}” from this recipe? The file itself is kept, in the Files tab.`)) return;
      change = () => api.removeFile(r.id, source.id);
    }
    try {
      const next = await change();
      if (signal.aborted) return;
      applyFiles(next);
      pop.close();
      sourcesMenu(); // still open, with the new state
    } catch (err) {
      if (!signal.aborted) window.alert(`Could not change the file: ${(err as Error).message}`);
    }
  }

  function chooseUploads() {
    pop.close();
    const picker = document.createElement("input");
    picker.type = "file";
    picker.multiple = true;
    picker.hidden = true;
    document.body.append(picker); // iOS ignores a picker that isn't in the page
    picker.addEventListener("change", () => {
      picker.remove();
      void upload([...(picker.files ?? [])]);
    });
    picker.addEventListener("cancel", () => picker.remove());
    picker.click();
  }

  async function upload(chosen: File[]) {
    if (!chosen.length || uploading !== null) return;
    const recipeId = r.id;
    const failed: string[] = [];
    const elsewhere: StoredFile[] = [];
    for (const [i, file] of chosen.entries()) {
      uploading = chosen.length > 1 ? `Uploading ${i + 1} of ${chosen.length}…` : "Uploading…";
      if (!signal.aborted) showFiles();
      try {
        const result = await uploadTo(recipeId, file);
        r = result.recipe;
        if (!result.attached && !r.sources.some((s) => s.id === result.file.id)) elsewhere.push(result.file);
      } catch (err) {
        failed.push(`${file.name}: ${(err as Error).message}`);
      }
    }
    uploading = null;
    if (signal.aborted) return;
    showFiles();
    if (failed.length) window.alert(`Could not upload:\n${failed.join("\n")}`);
    for (const file of elsewhere) await offerStored(file);
  }

  /** An uploaded file that another recipe already has: it can still be the image or the origin. */
  async function offerStored(file: StoredFile) {
    const owner = file.references.find((ref) => ref.role === "attachment")?.recipe ?? "another recipe";
    const known = `“${fileName(file)}” is already stored, attached to “${owner}”.`;
    let patch;
    if (isDisplayImage(file) && window.confirm(`${known} Use it as this recipe's display image?`)) patch = { image_id: file.id };
    else if (window.confirm(`${known} Set it as this recipe's origin?`) && mayReplaceOrigin(file.id)) patch = { source_id: file.id };
    if (!patch) return;
    try {
      const next = await api.patchRecipe(r.id, patch);
      if (!signal.aborted) applyFiles(next);
    } catch (err) {
      if (!signal.aborted) window.alert(`Could not link the file: ${(err as Error).message}`);
    }
  }

  function linkStored() {
    floating($(".sources-button", root), "above", {
      title: "Link a stored file",
      fields: edit.linkFields(),
      submit: { label: "Link", icon: "link" },
      setup: (form, s) => edit.setupLink(form, new Set(r.sources.map((x) => x.id)), s),
      save: async (form) => {
        const { file, role } = edit.readLink(form);
        if (role === "origin" && !mayReplaceOrigin(file.id)) throw new EditError("The origin was not changed");
        const free = !file.references.some((ref) => ref.role === "attachment");
        let next = free ? await api.attachFile(r.id, file.id) : r;
        if (role === "origin") next = await api.patchRecipe(r.id, { source_id: file.id });
        if (role === "image") next = await api.patchRecipe(r.id, { image_id: file.id });
        apply(next);
      },
    });
  }

  // --- Events (delegated, so they survive re-renders) -------------------------------------------

  function wire() {
    const opts = { signal };

    // Fires for the Print button and for the browser's own print command. The sheet is left
    // in place afterwards: some phones report the end of printing before they draw the pages.
    window.addEventListener("beforeprint", () => {
      sheet.innerHTML = printSheet(r, config);
      document.body.append(sheet);
    }, opts);

    root.addEventListener("contextmenu", (e) => {
      const target = e.target as HTMLElement;
      if (!canEdit() || e.shiftKey || target.closest(".editor")) return;
      const el = target.closest<HTMLElement>("[data-edit]");
      if (!el) return;
      e.preventDefault();
      const index = Number(el.dataset.index);
      switch (el.dataset.edit) {
        case "header": return editHeader(el);
        case "notes": return editNotes(el);
        case "tags": return void editTags(el);
        case "step": return editStep(el, index);
        case "line": return void editLine(el, index);
        case "config": return editConfig(el.dataset.id ?? config?.id);
      }
    }, opts);

    pill.addEventListener("contextmenu", (e) => {
      if (!canEdit() || e.shiftKey) return;
      e.preventDefault();
      editMeta();
    }, opts);

    root.addEventListener("click", (e) => {
      const target = e.target as HTMLElement;
      if (target.closest(".editor")) return;
      const list = target.closest(".list-add")?.closest<HTMLElement>("[data-list]")
        ?? (target.matches("[data-list]") ? target : null);
      if (list && canEdit()) {
        e.preventDefault();
        if (list.dataset.list === "steps") return addStep();
        if (list.dataset.list === "lines") return addLine();
        if (list.dataset.list === "configs") return addConfig();
      }
      const row = target.closest<HTMLButtonElement>(".ingredient");
      if (row && config) {
        const pressed = row.getAttribute("aria-pressed") !== "true";
        row.setAttribute("aria-pressed", String(pressed));
        const index = Number(row.closest<HTMLElement>("li")!.dataset.index);
        const done = checked.get(config.id) ?? new Set<number>();
        if (pressed) done.add(index);
        else done.delete(index);
        checked.set(config.id, done);
        return;
      }
      if (target.closest(".sources-button")) {
        sourcesMenu();
      } else if (target.closest(".config-button")) {
        configMenu();
      } else if (target.closest(".print-button")) {
        window.print();
      } else if (target.closest(".archive-button")) {
        void toggleArchived(target.closest<HTMLButtonElement>(".archive-button")!);
      }
    }, opts);

    // A plain click on a source file opens it in the viewer; Ctrl/⌘/middle click still opens a tab.
    pop.el.addEventListener("click", (e) => {
      const action = (e.target as HTMLElement).closest<HTMLElement>("[data-file-action]");
      if (action) {
        const name = action.dataset.fileAction!;
        if (name === "upload") return chooseUploads();
        if (name === "link") return linkStored();
        const chosen = r.sources.find((s) => s.id === action.closest<HTMLElement>("[data-file]")?.dataset.file);
        if (chosen) void changeFile(name, chosen);
        return;
      }
      const link = (e.target as HTMLElement).closest<HTMLElement>("[data-source]");
      if (!link || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
      const source = r.sources.find((s) => s.id === link.dataset.source);
      if (!source || !canView(source)) return;
      e.preventDefault();
      pop.close();
      openViewer(source);
    }, opts);

    pop.el.addEventListener("change", (e) => {
      const input = e.target as HTMLInputElement;
      if (input.name === "config") selectConfig(input.value);
    }, opts);
  }

  return () => {
    ac.abort();
    sheet.remove();
    closeEditor(false);
    document.title = "Recipe Book";
    setHeaderInfo(null);
  };
}
