// Autocomplete: a text input with a suggestion list below it. `autocomplete`
// takes any source of suggestions; `ingredientAutocomplete` is fed by
// /api/ingredients and used by the search page's ingredient boxes and by the
// recipe page's ingredient editor (which also offers "Create ‘…’"). The tag
// editor searches the cached tags (views/recipe-edit.ts).

import { api } from "./api";
import { debounce, esc } from "./dom";
import type { Ingredient } from "./types";

export type Choice = { ingredient: Ingredient } | { create: string };

export interface AutocompleteOptions {
  /** Offer a final "Create ‘<text>’" entry when no suggestion is an exact match. */
  allowCreate?: boolean;
  onChoose(choice: Choice): void;
  /** Keys the suggestion list did not use (e.g. Backspace in an empty box). */
  onKey?(e: KeyboardEvent): void;
}

export interface Source<T> {
  find(q: string, signal: AbortSignal): Promise<T[]>;
  /** The suggestion's row, as HTML. */
  row(item: T): string;
  /** Whether the item is what was typed (lower-cased), so "Create" is not offered. */
  exact(item: T, key: string): boolean;
  /** Whether the typed text (lower-cased) is already taken outside the list, so "Create" is not offered. */
  exists?(key: string): boolean;
  /** Shown when nothing matches. */
  empty: string;
}

export function ingredientAutocomplete(
  input: HTMLInputElement,
  menu: HTMLUListElement,
  signal: AbortSignal,
  options: AutocompleteOptions,
): void {
  autocomplete<Ingredient>(input, menu, signal, {
    allowCreate: options.allowCreate,
    onKey: options.onKey,
    onChoose: (choice) => options.onChoose("item" in choice ? { ingredient: choice.item } : choice),
  }, {
    find: (q, s) => api.findIngredients(q, s),
    row: (s) => `${esc(s.name)}${s.matched_alias ? ` <span class="muted">(${esc(s.matched_alias)})</span>` : ""}
        ${s.parent ? `<span class="muted parent">${esc(s.parent)}</span>` : ""}`,
    exact: (s, key) => s.name.toLowerCase() === key || s.matched_alias?.toLowerCase() === key,
    empty: "No matching ingredient",
  });
}

export interface GenericOptions<T> {
  allowCreate?: boolean;
  /** Also list suggestions for an empty box, when it gets focus. */
  browse?: boolean;
  onChoose(choice: { item: T } | { create: string }): void;
  onKey?(e: KeyboardEvent): void;
}

export function autocomplete<T>(
  input: HTMLInputElement,
  menu: HTMLUListElement,
  signal: AbortSignal,
  options: GenericOptions<T>,
  source: Source<T>,
): void {
  let suggestions: T[] = [];
  let create: string | null = null;
  let active = -1;
  let pending: AbortController | null = null;
  const count = () => suggestions.length + (create ? 1 : 0);

  const closeMenu = () => {
    menu.hidden = true;
    suggestions = [];
    create = null;
    active = -1;
  };

  const renderMenu = () => {
    menu.hidden = count() === 0 && !input.value.trim();
    const rows = suggestions.map((s, i) => `
      <li role="option" data-index="${i}" class="${i === active ? "active" : ""}" aria-selected="${i === active}">
        ${source.row(s)}
      </li>`);
    if (create) {
      const i = suggestions.length;
      rows.push(`<li role="option" data-index="${i}" class="create ${i === active ? "active" : ""}" aria-selected="${i === active}">
        Create <strong>‘${esc(create)}’</strong></li>`);
    }
    menu.innerHTML = rows.length ? rows.join("") : `<li class="muted empty">${esc(source.empty)}</li>`;
  };

  const lookup = debounce(async () => {
    const q = input.value.trim();
    pending?.abort();
    if (!q && !options.browse) return closeMenu();
    const controller = new AbortController();
    pending = controller;
    try {
      suggestions = await source.find(q, controller.signal);
      const key = q.toLowerCase();
      const exact = suggestions.some((s) => source.exact(s, key)) || !!source.exists?.(key);
      create = options.allowCreate && q && !exact ? q : null;
      active = count() ? 0 : -1;
      if (document.activeElement === input) renderMenu();
    } catch (err) {
      if (!controller.signal.aborted) console.error(err);
    }
  }, 150);

  const choose = (index: number) => {
    const choice: { item: T } | { create: string } | null =
      index < suggestions.length && index >= 0
        ? { item: suggestions[index] }
        : create && index === suggestions.length
          ? { create }
          : null;
    if (!choice) return;
    closeMenu();
    options.onChoose(choice);
  };

  const on = <K extends keyof HTMLElementEventMap>(
    target: EventTarget, type: K, handler: (e: HTMLElementEventMap[K]) => void,
  ) => target.addEventListener(type, handler as EventListener, { signal });

  on(menu, "mousedown", (e) => {
    e.preventDefault(); // keep focus in the input
    const li = (e.target as HTMLElement).closest<HTMLElement>("li[data-index]");
    if (li) choose(Number(li.dataset.index));
  });
  on(input, "input", lookup);
  if (options.browse) on(input, "focus", lookup);
  on(input, "blur", () => {
    pending?.abort();
    closeMenu();
  });
  on(input, "keydown", (e) => {
    const open = !menu.hidden && count() > 0;
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && open) {
      e.preventDefault();
      active = (active + (e.key === "ArrowDown" ? 1 : -1) + count()) % count();
      renderMenu();
    } else if (e.key === "Enter" && open && active >= 0) {
      e.preventDefault();
      choose(active);
    } else if (e.key === "Escape" && !menu.hidden) {
      e.stopPropagation(); // closing the list, not whatever the input sits in
      closeMenu();
    } else {
      options.onKey?.(e);
    }
  });
}
