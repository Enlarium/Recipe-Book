// The recipe page's editors: the fields each one shows and how they read back
// into an API request. views/recipe.ts decides where an editor opens and what
// happens after a save.

import { ingredientAutocomplete } from "../autocomplete";
import { esc, quantity, tagChecklist } from "../dom";
import { EditError, field, markChanged, parseMinutes, parseQuantity, text } from "../editing";
import { icon } from "../icons";
import type {
  Configuration,
  ConfigurationInput,
  IngredientLine,
  IngredientOption,
  LineInput,
  OptionInput,
  RecipeDetail,
  RecipePatch,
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
    <p class="field-help muted">Servings belong to the configuration: right-click the configuration button.</p>`;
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

export function tagFields(categories: TagCategory[], r: RecipeDetail): string {
  const selected = new Set(r.tags.map((t) => t.id));
  return `<div class="tag-editor">${categories
    .map((c) => `<fieldset class="tag-group"><legend>${esc(c.name)}</legend>${tagChecklist(c.tags, selected)}</fieldset>`)
    .join("")}</div>`;
}

export function readTags(form: HTMLFormElement): RecipePatch {
  const ids = [...form.querySelectorAll<HTMLInputElement>(".tag-editor input:checked")].map((i) => i.value);
  return { tag_ids: [...new Set(ids)] };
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
