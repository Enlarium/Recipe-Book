// The recipe page's editors: the fields each one shows and how they read back
// into an API request. views/recipe.ts decides where an editor opens and what
// happens after a save.

import { api } from "../api";
import { autocomplete, ingredientAutocomplete } from "../autocomplete";
import { debounce, esc, quantity } from "../dom";
import { EditError, field, markChanged, parseMinutes, parseQuantity, text } from "../editing";
import { fileDetail, fileName, isDisplayImage } from "../files";
import { icon } from "../icons";
import { editHintLower } from "../touch";
import type {
  Configuration,
  ConfigurationInput,
  IngredientLine,
  IngredientOption,
  LineInput,
  OptionInput,
  RecipeDetail,
  RecipePatch,
  StoredFile,
  Tag,
  TagCategory,
  Unit,
} from "../types";

// --- Small field builders -------------------------------------------------------------

export function input(name: string, label: string, value: unknown, attrs = ""): string {
  return `<label class="field"><span class="field-label">${esc(label)}</span>
    <input class="text-input" name="${name}" value="${esc(value ?? "")}" autocomplete="off" ${attrs}></label>`;
}

export function textarea(name: string, label: string, value: unknown, rows = 3): string {
  return `<label class="field"><span class="field-label">${esc(label)}</span>
    <textarea class="text-input" name="${name}" rows="${rows}">${esc(value ?? "")}</textarea></label>`;
}

function checkbox(name: string, label: string, checked: boolean, attrs = ""): string {
  return `<label class="check field-check"><input type="checkbox" name="${name}" ${checked ? "checked" : ""} ${attrs}>
    <span>${esc(label)}</span></label>`;
}

/**
 * A number field that shows a friendly form (fractions) but, left alone,
 * sends back the exact stored value.
 */
function amountInput(name: string, label: string, raw: string | number | null, attrs = ""): string {
  const shown = quantity(raw);
  return `<label class="field"><span class="field-label">${esc(label)}</span>
    <input class="text-input" name="${name}" value="${esc(shown)}" data-shown="${esc(shown)}"
      data-raw="${esc(raw ?? "")}" inputmode="decimal" autocomplete="off" ${attrs}></label>`;
}

function readAmount(root: ParentNode, name: string, label: string): string | null {
  const el = field(root, name);
  if (el.value === el.dataset.shown) return el.dataset.raw || null;
  return parseQuantity(el.value, label);
}

function minutesValue(seconds: number | null): string {
  return seconds == null ? "" : String(Math.round((seconds / 60) * 100) / 100);
}

/** Buttons that move the editor's row up or down its list (see `setupMove`). */
export const moveButtons = `
  <button type="button" class="icon-button small" data-move="-1" aria-label="Move up" title="Move up">${icon("arrow_upward")}</button>
  <button type="button" class="icon-button small" data-move="1" aria-label="Move down" title="Move down">${icon("arrow_downward")}</button>`;

/** The rows of a list, without its "click to add" filler. */
export function rowsOf(list: Element): Element[] {
  return [...list.children].filter((el) => !el.classList.contains("list-add"));
}

export function setupMove(form: HTMLFormElement, row: HTMLElement, signal: AbortSignal): void {
  form.addEventListener("click", (e) => {
    const step = (e.target as HTMLElement).closest<HTMLElement>("[data-move]")?.dataset.move;
    const list = row.parentElement;
    if (!step || !list) return;
    const rows = rowsOf(list);
    const at = rows.indexOf(row);
    const to = at + Number(step);
    if (to < 0 || to >= rows.length) return;
    if (step === "-1") rows[to].before(row);
    else rows[to].after(row);
    markChanged(form);
    row.scrollIntoView({ block: "nearest" });
    (e.target as HTMLElement).closest<HTMLElement>("button")?.focus();
  }, { signal });
}

// --- Recipe header, notes, times and rating, tags ----------------------------------------

export function headerFields(r: RecipeDetail): string {
  return input("name", "Name", r.name, "required") + textarea("description", "Description", r.description, 2);
}

export function readHeader(form: HTMLFormElement): RecipePatch {
  const name = text(form, "name");
  if (!name) throw new EditError("The recipe needs a name");
  return { name, description: text(form, "description") };
}

export function notesFields(r: RecipeDetail): string {
  return textarea("notes", "Notes", r.notes, 5);
}

export function readNotes(form: HTMLFormElement): RecipePatch {
  return { notes: text(form, "notes") };
}

export function metaFields(r: RecipeDetail): string {
  return `
    <label class="field"><span class="field-label">Rating</span>
      <select class="text-input" name="rating">
        <option value="">No rating</option>
        ${[1, 2, 3, 4, 5].map((n) => `<option value="${n}" ${r.rating === n ? "selected" : ""}>${"★".repeat(n)}${"☆".repeat(5 - n)}</option>`).join("")}
      </select></label>
    <div class="field-row">
      ${input("prep", "Prep (min)", minutesValue(r.preparation_time_seconds), 'inputmode="decimal"')}
      ${input("cook", "Cook (min)", minutesValue(r.cooking_time_seconds), 'inputmode="decimal"')}
      ${input("rest", "Rest (min)", minutesValue(r.resting_time_seconds), 'inputmode="decimal"')}
    </div>
    <p class="field-help muted">Servings belong to the configuration: ${editHintLower().replace(" to edit", "")} the configuration button.</p>`;
}

export function readMeta(form: HTMLFormElement): RecipePatch {
  const rating = field<HTMLSelectElement>(form, "rating").value;
  return {
    rating: rating ? Number(rating) : null,
    preparation_time_seconds: parseMinutes(field(form, "prep").value, "Prep time"),
    cooking_time_seconds: parseMinutes(field(form, "cook").value, "Cook time"),
    resting_time_seconds: parseMinutes(field(form, "rest").value, "Rest time"),
  };
}

/** The tag groups the editor offers, in order. Other categories' tags (Ingredient,
 * Rating) are kept as they are: ingredients come from the ingredient list. */
const TAG_GROUPS = [
  { category: "Recipe category", label: "Category" },
  { category: "Season", label: "Season" },
  { category: "Equipment", label: "Equipment" },
] as const;

const EDITABLE = new Set<string>(TAG_GROUPS.map((g) => g.category));

function tagChip(name: string, attr: string): string {
  return `<span class="chip" ${attr}>${esc(name)}
    <button type="button" class="chip-remove" aria-label="Remove ${esc(name)}">${icon("close")}</button></span>`;
}

export function tagFields(r: RecipeDetail): string {
  const kept = r.tags.filter((t) => !EDITABLE.has(t.category)).map((t) => t.id);
  return `<div class="tag-editor" data-keep="${esc(kept.join(" "))}">${TAG_GROUPS.map((g) => `
    <div class="tag-group" data-category="${esc(g.category)}">
      <span class="field-label">${esc(g.label)}</span>
      <div class="chips">${r.tags
        .filter((t) => t.category === g.category)
        .map((t) => tagChip(t.name, `data-id="${esc(t.id)}"`))
        .join("")}</div>
      <div class="autocomplete">
        <input class="text-input" type="text" autocomplete="off" aria-label="Add a ${esc(g.label.toLowerCase())} tag"
          placeholder="Type to search or create">
        <ul class="suggestions" role="listbox" hidden></ul>
      </div>
    </div>`).join("")}
  </div>`;
}

/** Wire each group's search box: pick an existing tag or create one on save. */
export function setupTags(form: HTMLFormElement, categories: TagCategory[], r: RecipeDetail, signal: AbortSignal): void {
  form.addEventListener("click", (e) => {
    const chip = (e.target as HTMLElement).closest(".chip-remove")?.closest(".chip");
    if (!chip) return;
    const box = chip.closest(".tag-group")!.querySelector<HTMLInputElement>("input")!;
    chip.remove();
    markChanged(form);
    box.focus();
  }, { signal });

  form.querySelectorAll<HTMLElement>(".tag-group").forEach((group) => {
    const category = group.dataset.category!;
    const chips = group.querySelector<HTMLElement>(".chips")!;
    const box = group.querySelector<HTMLInputElement>("input")!;
    // The recipe's archived tags are not in the lists; offer them too.
    const listed = categories.find((c) => c.name === category)?.tags ?? [];
    const ids = new Set(listed.map((t) => t.id));
    const all = [...listed, ...r.tags.filter((t) => t.category === category && !ids.has(t.id))];
    const names = new Map(all.map((t) => [t.id, t.name]));
    const chosen = () => [...chips.querySelectorAll<HTMLElement>(".chip")];
    const chosenNames = () => new Set(chosen().map((c) => (c.dataset.id ? names.get(c.dataset.id) ?? "" : c.dataset.new!).toLowerCase()));

    const add = (chip: string) => {
      chips.insertAdjacentHTML("beforeend", chip);
      box.value = "";
      markChanged(form);
    };

    autocomplete<Tag>(box, group.querySelector<HTMLUListElement>(".suggestions")!, signal, {
      allowCreate: true,
      browse: true,
      onChoose(choice) {
        const taken = chosenNames();
        if ("item" in choice) {
          if (!taken.has(choice.item.name.toLowerCase())) add(tagChip(choice.item.name, `data-id="${esc(choice.item.id)}"`));
          else box.value = "";
          return;
        }
        const name = choice.create.trim();
        if (taken.has(name.toLowerCase())) return void (box.value = "");
        // A typed name that matches an existing tag picks that tag.
        const existing = all.find((t) => t.name.toLowerCase() === name.toLowerCase());
        add(existing ? tagChip(existing.name, `data-id="${esc(existing.id)}"`) : tagChip(name, `data-new="${esc(name)}" title="New tag, created on save"`));
      },
      onKey(e) {
        if (e.key === "Backspace" && !box.value) {
          const last = chosen().at(-1);
          if (last) {
            last.remove();
            markChanged(form);
          }
        }
      },
    }, {
      async find(q) {
        const key = q.toLowerCase();
        const taken = chosenNames();
        return all
          .filter((t) => !taken.has(t.name.toLowerCase()) && t.name.toLowerCase().includes(key))
          .sort((a, b) => Number(!a.name.toLowerCase().startsWith(key)) - Number(!b.name.toLowerCase().startsWith(key)));
      },
      row: (t) => `${esc(t.name)}${t.parent_id && names.has(t.parent_id) ? `<span class="muted parent">${esc(names.get(t.parent_id)!)}</span>` : ""}`,
      exact: (t, key) => t.name.toLowerCase() === key,
      exists: (key) => chosenNames().has(key),
      empty: "No matching tag",
    });
  });
}

export function readTags(form: HTMLFormElement): RecipePatch {
  const editor = form.querySelector<HTMLElement>(".tag-editor")!;
  const ids = (editor.dataset.keep ?? "").split(" ").filter(Boolean);
  const newTags: { category: string; name: string }[] = [];
  editor.querySelectorAll<HTMLElement>(".tag-group").forEach((group) => {
    group.querySelectorAll<HTMLElement>(".chip").forEach((chip) => {
      if (chip.dataset.id) ids.push(chip.dataset.id);
      else if (chip.dataset.new) newTags.push({ category: group.dataset.category!, name: chip.dataset.new });
    });
    const typed = group.querySelector<HTMLInputElement>("input")!.value.trim();
    if (typed) throw new EditError(`Pick or create “${typed}” from the list, or clear the box`);
  });
  return { tag_ids: [...new Set(ids)], ...(newTags.length ? { new_tags: newTags } : {}) };
}

// --- Instructions -------------------------------------------------------------------------

export function stepFields(step: string, number: number): string {
  return textarea("step", `Step ${number}`, step, 4);
}

export function readStep(form: HTMLFormElement): string {
  const step = text(form, "step");
  if (!step) throw new EditError("A step needs some text. To remove it, use Delete.");
  return step;
}

// --- Ingredient lines ------------------------------------------------------------------------

function unitOptions(all: Unit[], selected: string | null): string {
  const groups = new Map<string, Unit[]>();
  for (const u of all) groups.set(u.unit_type, [...(groups.get(u.unit_type) ?? []), u]);
  return `<option value="">—</option>${[...groups]
    .map(([type, list]) => `<optgroup label="${esc(type)}">${list
      .map((u) => `<option value="${esc(u.id)}" ${u.id === selected ? "selected" : ""}>${esc(u.abbreviation)}${
        u.name !== u.abbreviation ? ` (${esc(u.name)})` : ""}</option>`)
      .join("")}</optgroup>`)
    .join("")}`;
}

function optionFields(o: IngredientOption | null, allUnits: Unit[], substitution: boolean): string {
  return `
    <fieldset class="option-fields ${substitution ? "substitution" : ""}"
      ${o ? `data-ingredient-id="${esc(o.ingredient_id)}" data-chosen="${esc(o.ingredient)}"` : ""}>
      ${substitution ? `<legend>Or instead <button type="button" class="link-button" data-remove-sub>Remove</button></legend>` : ""}
      <div class="field autocomplete">
        <label class="field-label">${substitution ? "Substitute" : "Ingredient"}
          <input class="text-input" name="ingredient" value="${esc(o?.ingredient ?? "")}" autocomplete="off"
            placeholder="Type to search or create"></label>
        <ul class="suggestions" role="listbox" hidden></ul>
      </div>
      <div class="field-row">
        ${amountInput("quantity", "Amount", o?.quantity ?? null)}
        <label class="field"><span class="field-label">Unit</span>
          <select class="text-input" name="unit">${unitOptions(allUnits, o?.unit_id ?? null)}</select></label>
      </div>
      ${input("preparation", "Preparation", o?.preparation, 'placeholder="e.g. chopped"')}
      ${input("notes", "Notes", o?.notes)}
    </fieldset>`;
}

export function lineFields(line: IngredientLine | null, allUnits: Unit[]): string {
  return `
    ${optionFields(line, allUnits, false)}
    <div class="substitutions">${(line?.substitutions ?? []).map((s) => optionFields(s, allUnits, true)).join("")}</div>
    <button type="button" class="link-button" data-add-sub>${icon("add")} Add a substitution</button>
    ${input("line_notes", "Line notes", line?.line_notes)}`;
}

function setupOption(fs: HTMLFieldSetElement, signal: AbortSignal): void {
  const name = field(fs, "ingredient");
  ingredientAutocomplete(name, fs.querySelector<HTMLUListElement>(".suggestions")!, signal, {
    allowCreate: true,
    onChoose(choice) {
      if ("ingredient" in choice) {
        name.value = choice.ingredient.name;
        fs.dataset.ingredientId = choice.ingredient.id;
        fs.dataset.chosen = choice.ingredient.name;
      } else {
        name.value = choice.create;
        delete fs.dataset.ingredientId;
        delete fs.dataset.chosen;
      }
    },
  });
}

export function setupLine(form: HTMLFormElement, allUnits: Unit[], signal: AbortSignal): void {
  form.querySelectorAll<HTMLFieldSetElement>(".option-fields").forEach((fs) => setupOption(fs, signal));
  form.addEventListener("click", (e) => {
    const target = e.target as HTMLElement;
    if (target.closest("[data-add-sub]")) {
      const subs = form.querySelector(".substitutions")!;
      subs.insertAdjacentHTML("beforeend", optionFields(null, allUnits, true));
      const fs = subs.lastElementChild as HTMLFieldSetElement;
      setupOption(fs, signal);
      field(fs, "ingredient").focus();
      markChanged(form);
    } else if (target.closest("[data-remove-sub]")) {
      target.closest(".option-fields")?.remove();
      markChanged(form);
    }
  }, { signal });
}

function readOption(fs: HTMLFieldSetElement): OptionInput {
  const name = field(fs, "ingredient").value.trim();
  if (!name) throw new EditError("Every ingredient and substitute needs a name");
  const id = fs.dataset.ingredientId;
  const which = id && fs.dataset.chosen === name ? { ingredient_id: id } : { ingredient_name: name };
  return {
    ...which,
    quantity: readAmount(fs, "quantity", `The amount of ${name}`),
    unit_id: field<HTMLSelectElement>(fs, "unit").value || null,
    preparation: text(fs, "preparation"),
    notes: text(fs, "notes"),
  };
}

export function readLine(form: HTMLFormElement): LineInput {
  const [main, ...subs] = form.querySelectorAll<HTMLFieldSetElement>(".option-fields");
  return { option: readOption(main), substitutions: subs.map(readOption), line_notes: text(form, "line_notes") };
}

function optionInput(o: IngredientOption): OptionInput {
  return {
    ingredient_id: o.ingredient_id,
    quantity: o.quantity == null ? null : String(o.quantity),
    unit_id: o.unit_id,
    preparation: o.preparation,
    notes: o.notes,
  };
}

/** A stored line as the API takes it back, unchanged. */
export function lineInput(line: IngredientLine): LineInput {
  return { option: optionInput(line), substitutions: line.substitutions.map(optionInput), line_notes: line.line_notes };
}

/** A configuration's own fields, unchanged (for a request that only replaces its lines). */
export function configurationInput(c: Configuration): ConfigurationInput {
  return { name: c.name, description: c.description, servings: c.servings == null ? null : String(c.servings) };
}

// --- Configurations ----------------------------------------------------------------------------

export function configFields(c: Configuration): string {
  return `
    ${input("name", "Name", c.name, "required")}
    ${amountInput("servings", "Servings", c.servings)}
    ${textarea("description", "Description", c.description, 2)}
    ${checkbox("default", c.is_default ? "Default configuration" : "Make this the default", c.is_default, c.is_default ? "disabled" : "")}`;
}

export function readConfig(form: HTMLFormElement): ConfigurationInput {
  const name = text(form, "name");
  if (!name) throw new EditError("The configuration needs a name");
  const servings = readAmount(form, "servings", "Servings");
  if (servings != null && Number(servings) <= 0) throw new EditError("Servings must be more than 0");
  const makeDefault = field(form, "default");
  return {
    name,
    servings,
    description: text(form, "description"),
    make_default: makeDefault.checked && !makeDefault.disabled,
  };
}

export function newConfigFields(current: Configuration | undefined): string {
  return `
    ${input("name", "Name", "", 'required placeholder="e.g. Double batch"')}
    ${amountInput("servings", "Servings", null)}
    ${textarea("description", "Description", "", 2)}
    ${current ? checkbox("copy", `Copy the ingredients of “${current.name}”`, true) : ""}
    ${checkbox("default", "Make this the default", !current)}`;
}

export function readNewConfig(form: HTMLFormElement, current: Configuration | undefined) {
  const base = readConfig(form);
  const copy = form.querySelector<HTMLInputElement>('[name="copy"]')?.checked ?? false;
  return { ...base, make_default: field(form, "default").checked, copy_from: copy && current ? current.id : null };
}

// --- Linking a stored file ------------------------------------------------------------------

type LinkRole = "attachment" | "origin" | "image";

/** The files each open link form has found, and the chosen one. */
const linkForms = new WeakMap<HTMLFormElement, { files: StoredFile[]; chosen: StoredFile | null }>();

export function linkFields(): string {
  return `
    ${input("file-search", "Find a file by name", "", 'type="search"')}
    <div class="file-choices" role="radiogroup" aria-label="Stored files"><p class="muted">Loading…</p></div>
    <label class="field"><span class="field-label">Link it as</span>
      <select class="text-input" name="role">
        <option value="attachment">An attachment</option>
        <option value="origin">The origin (the document this recipe came from)</option>
        <option value="image">The display image</option>
      </select></label>
    <p class="field-help muted" data-link-note hidden></p>`;
}

/** Search as you type; `linked` are the files the recipe already has. */
export function setupLink(form: HTMLFormElement, linked: Set<string>, signal: AbortSignal): void {
  const state: { files: StoredFile[]; chosen: StoredFile | null } = { files: [], chosen: null };
  linkForms.set(form, state);
  const list = form.querySelector<HTMLElement>(".file-choices")!;
  const search = field(form, "file-search");
  const role = field<HTMLSelectElement>(form, "role");
  const note = form.querySelector<HTMLElement>("[data-link-note]")!;
  let request: AbortController | null = null;

  const showRoles = () => {
    const f = state.chosen;
    const owner = f?.references.find((ref) => ref.role === "attachment")?.recipe;
    const [attachment, , image] = role.options;
    attachment.disabled = Boolean(owner);
    image.disabled = Boolean(f && !isDisplayImage(f));
    if (role.selectedOptions[0]?.disabled) role.value = owner ? "origin" : "attachment";
    note.hidden = !owner;
    note.textContent = owner ? `It is attached to “${owner}”, so here it can only be the origin${image.disabled ? "" : " or the display image"}.` : "";
  };

  const draw = () => {
    list.innerHTML = state.files.map((f) => {
      const recipes = [...new Set(f.references.map((ref) => ref.recipe))];
      return `<button type="button" class="menu-item" role="radio" aria-checked="${f === state.chosen}" data-choice="${esc(f.id)}">
        ${icon(isDisplayImage(f) ? "image" : "description")}<span><span class="menu-label">${esc(fileName(f))}</span>
        <span class="menu-detail">${esc([fileDetail(f), recipes.length ? `used by ${recipes.join(", ")}` : "not used"].filter(Boolean).join(" · "))}</span></span>
      </button>`;
    }).join("") || `<p class="muted">${search.value.trim() ? "No other files match." : "There are no other files."}</p>`;
  };

  const load = async () => {
    request?.abort();
    const mine = (request = new AbortController());
    try {
      const found = await api.findFiles(search.value.trim(), mine.signal);
      if (mine.signal.aborted || signal.aborted) return;
      state.files = found.filter((f) => !linked.has(f.id));
      state.chosen = state.files.find((f) => f.id === state.chosen?.id) ?? null;
      draw();
      showRoles();
    } catch (err) {
      if (!mine.signal.aborted && !signal.aborted) list.innerHTML = `<p class="error">Could not load the files: ${esc((err as Error).message)}</p>`;
    }
  };

  search.addEventListener("input", debounce(() => void load(), 200), { signal });
  list.addEventListener("click", (e) => {
    const id = (e.target as HTMLElement).closest<HTMLElement>("[data-choice]")?.dataset.choice;
    if (!id) return;
    state.chosen = state.files.find((f) => f.id === id) ?? null;
    list.querySelectorAll("[data-choice]").forEach((b) => b.setAttribute("aria-checked", String((b as HTMLElement).dataset.choice === id)));
    showRoles();
  }, { signal });
  signal.addEventListener("abort", () => request?.abort());
  void load();
}

export function readLink(form: HTMLFormElement): { file: StoredFile; role: LinkRole } {
  const file = linkForms.get(form)?.chosen;
  if (!file) throw new EditError("Choose a file from the list");
  return { file, role: field<HTMLSelectElement>(form, "role").value as LinkRole };
}
