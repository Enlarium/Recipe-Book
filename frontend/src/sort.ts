// The sort row of the search page and the list tabs: a field, and a button that
// turns the order around. Each field has the direction it starts in.

import { $, esc } from "./dom";
import { icon } from "./icons";

export interface SortField {
  value: string;
  label: string;
  /** Starts from the highest, as for counts. */
  descFirst?: boolean;
  /** Has no direction (a random order): the button is greyed out. */
  unordered?: boolean;
}

export interface SortOrder {
  field: string;
  desc: boolean;
}

/** The order in a page's URL (sort=&dir=); the first field is the default. */
export function readSort(p: URLSearchParams, fields: SortField[]): SortOrder {
  const field = fields.find((f) => f.value === p.get("sort")) ?? fields[0];
  const dir = p.get("dir");
  const desc = dir === "desc" || (dir !== "asc" && Boolean(field.descFirst));
  return { field: field.value, desc: desc && !field.unordered };
}

/** Write the order into the URL, leaving out what is the default anyway. */
export function writeSort(p: URLSearchParams, fields: SortField[], order: SortOrder): void {
  const field = fields.find((f) => f.value === order.field) ?? fields[0];
  if (field !== fields[0]) p.set("sort", field.value);
  if (!field.unordered && order.desc !== Boolean(field.descFirst)) p.set("dir", order.desc ? "desc" : "asc");
}

export function sortRow(fields: SortField[], order: SortOrder): string {
  return `<div class="sort-row">
    <label class="sort-field">${icon("sort")}
      <select aria-label="Sort by">${fields.map((f) =>
        `<option value="${esc(f.value)}" ${f.value === order.field ? "selected" : ""}>Sort: ${esc(f.label)}</option>`).join("")}</select>
      ${icon("arrow_down")}</label>
    <button type="button" class="tile sort-direction"></button>
  </div>`;
}

/** Make the row in `root` work: `order` is updated in place, then `changed` runs. */
export function wireSort(root: HTMLElement, fields: SortField[], order: SortOrder, changed: () => void, signal: AbortSignal): void {
  const select = $<HTMLSelectElement>(".sort-field select", root);
  const button = $<HTMLButtonElement>(".sort-direction", root);
  const current = () => fields.find((f) => f.value === order.field) ?? fields[0];
  const show = () => {
    button.disabled = Boolean(current().unordered);
    button.innerHTML = `${icon(order.desc ? "arrow_downward" : "arrow_upward")}<span>${order.desc ? "Desc" : "Asc"}</span>`;
    button.title = button.disabled ? "A shuffled list has no direction"
      : order.desc ? "Descending; click for ascending" : "Ascending; click for descending";
    button.setAttribute("aria-label", button.title);
  };
  show();
  select.addEventListener("change", () => {
    order.field = select.value;
    order.desc = Boolean(current().descFirst);
    show();
    changed();
  }, { signal });
  button.addEventListener("click", () => {
    order.desc = !order.desc;
    show();
    changed();
  }, { signal });
}
