// In-place editors: a section of the page is swapped for a small form with
// Save / Cancel (and sometimes Delete). Only one editor is open at a time:
// asking for another while the open one has unsaved changes points at it
// instead of throwing the changes away.
//
// Enter in a text field or Ctrl/⌘+Enter in a text area saves; Escape cancels.
// A left click outside the editor closes it when nothing changed, or flashes it
// when something did; either way that click does nothing else.

import { canEdit } from "./access";
import { HttpError } from "./api";
import { esc } from "./dom";
import { icon, type IconName } from "./icons";

/** A problem with what was typed, shown in the editor like a server error. */
export class EditError extends Error {}

export interface EditorOptions {
  /** The element the form goes into. */
  host: HTMLElement;
  /** True when `host` was made for this editor: Cancel removes it. Otherwise Cancel puts its content back. */
  created?: boolean;
  title?: string;
  /** The form's fields (HTML). */
  fields: string;
  /** Extra buttons on the left of the action bar (HTML). */
  extraActions?: string;
  /** Store the change; the caller re-renders the page afterwards. Throw to show an error. */
  save(form: HTMLFormElement): Promise<void>;
  /** The submit button, when it is not a plain Save (a confirmed deletion, say). */
  submit?: { label: string; icon: IconName; danger?: boolean };
  remove?: { label: string; confirm?: string; run(): Promise<void> };
  /** Wire up the fields (autocomplete, add/remove rows…); listeners should use `signal`. */
  setup?(form: HTMLFormElement, signal: AbortSignal): void;
  /** Called after Cancel restored the page. */
  onCancel?(): void;
}

interface OpenEditor {
  host: HTMLElement;
  form: HTMLFormElement;
  snapshot: string;
  ac: AbortController;
  restore(): void;
}

let current: OpenEditor | null = null;

/** Everything the user can change in a form, as one comparable string. */
function snapshot(form: HTMLFormElement): string {
  return JSON.stringify(
    [...form.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>("input, textarea, select")].map(
      (el) => (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio") ? el.checked : el.value),
    ).concat(form.dataset.state ?? ""),
  );
}

export function isEditing(): boolean {
  return current !== null;
}

/** Close the open editor. `restore` puts the section back as it was (Cancel); a re-render passes false. */
export function closeEditor(restore = true): void {
  const open = current;
  if (!open) return;
  current = null;
  open.ac.abort();
  if (restore) open.restore();
}

/**
 * Make room for a new editor. True when none is open, or the open one had no
 * changes (it is closed). False when it has changes: it is highlighted instead.
 */
export function claimEditor(): boolean {
  if (!current) return true;
  if (!current.form.isConnected || snapshot(current.form) === current.snapshot) {
    closeEditor();
    return true;
  }
  const form = current.form;
  form.classList.remove("flash");
  void form.offsetWidth; // restart the animation
  form.classList.add("flash");
  form.scrollIntoView({ block: "nearest", behavior: "smooth" });
  form.querySelector<HTMLElement>("input, textarea, select")?.focus({ preventScroll: true });
  return false;
}

// Click-away. Pointerdown decides; the click that follows is swallowed so it
// neither navigates away nor, on a list's background, opens another editor.
let swallowClick = false;
document.addEventListener("pointerdown", (e) => {
  swallowClick = false;
  if (!current || e.button !== 0 || !e.isPrimary) return;
  const target = e.target as Node;
  if (!target.isConnected || current.host.contains(target)) return;
  if (target instanceof Element && target.closest("dialog[open]")) return; // e.g. the file viewer
  swallowClick = true;
  claimEditor();
}, true);
// The swallowed click must not move focus either: after a flash, focus stays in
// the editor, so Enter saves it instead of following the link that was clicked.
document.addEventListener("mousedown", (e) => {
  if (swallowClick) e.preventDefault();
}, true);
document.addEventListener("click", (e) => {
  if (!swallowClick) return;
  swallowClick = false;
  e.preventDefault();
  e.stopPropagation();
}, true);

/** Record that the form changed in a way its fields don't show (e.g. a row moved). */
export function markChanged(form: HTMLFormElement): void {
  form.dataset.state = String(Number(form.dataset.state ?? 0) + 1);
}

export function errorMessage(err: unknown): string {
  if (err instanceof EditError || err instanceof HttpError) return err.message;
  return `Could not save: ${(err as Error).message}`;
}

export function openEditor(o: EditorOptions): HTMLFormElement | null {
  if (!canEdit() || !claimEditor()) {
    if (o.created) o.host.remove();
    return null;
  }
  const previous = o.created ? null : [...o.host.childNodes];
  const ac = new AbortController();
  o.host.classList.add("editing");
  o.host.replaceChildren();
  o.host.insertAdjacentHTML("beforeend", `
    <form class="editor" novalidate>
      ${o.title ? `<div class="editor-title">${esc(o.title)}</div>` : ""}
      <div class="editor-fields">${o.fields}</div>
      <p class="editor-error error" role="alert" hidden></p>
      <div class="editor-actions">
        <span class="editor-actions-start">
          ${o.extraActions ?? ""}
          ${o.remove ? `<button type="button" class="button small danger" data-action="delete">${icon("delete")}<span>${esc(o.remove.label)}</span></button>` : ""}
        </span>
        <button type="button" class="button small" data-action="cancel">Cancel</button>
        <button type="submit" class="button small ${o.submit?.danger ? "danger" : "primary"}">${icon(o.submit?.icon ?? "check")}<span>${esc(o.submit?.label ?? "Save")}</span></button>
      </div>
    </form>`);
  const form = o.host.querySelector<HTMLFormElement>("form.editor")!;
  const errorBox = form.querySelector<HTMLElement>(".editor-error")!;

  const restore = () => {
    o.host.classList.remove("editing");
    if (previous) o.host.replaceChildren(...previous);
    else o.host.remove();
    o.onCancel?.();
  };

  const run = async (action: () => Promise<void>) => {
    errorBox.hidden = true;
    form.classList.add("busy");
    const buttons = [...form.querySelectorAll<HTMLButtonElement>("button")];
    const enabled = buttons.filter((b) => !b.disabled);
    enabled.forEach((b) => (b.disabled = true));
    try {
      await action();
      if (current?.form === form) closeEditor(false);
    } catch (err) {
      if (!form.isConnected) return;
      errorBox.textContent = errorMessage(err);
      errorBox.hidden = false;
      enabled.forEach((b) => (b.disabled = false));
    } finally {
      form.classList.remove("busy");
    }
  };

  const opts = { signal: ac.signal };
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!form.classList.contains("busy")) void run(() => o.save(form));
  }, opts);
  form.addEventListener("click", (e) => {
    const action = (e.target as HTMLElement).closest<HTMLElement>("[data-action]")?.dataset.action;
    if (action === "cancel") closeEditor();
    else if (action === "delete" && o.remove) {
      if (o.remove.confirm && !window.confirm(o.remove.confirm)) return;
      void run(o.remove.run);
    }
  }, opts);
  form.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeEditor();
    } else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      form.requestSubmit();
    }
  }, opts);

  o.setup?.(form, ac.signal);
  current = { host: o.host, form, snapshot: snapshot(form), ac, restore };
  const first = form.querySelector<HTMLElement>("input:not([type=hidden]):not([type=checkbox]), textarea, select");
  first?.focus();
  if (first instanceof HTMLTextAreaElement || (first instanceof HTMLInputElement && /^(text|search|url|tel|password)?$/.test(first.type))) {
    first.setSelectionRange(first.value.length, first.value.length);
  }
  form.scrollIntoView({ block: "nearest" });
  return form;
}

// --- Reading fields ----------------------------------------------------------------

export function field<T extends HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement = HTMLInputElement>(
  root: ParentNode, name: string,
): T {
  const el = root.querySelector<T>(`[name="${name}"]`);
  if (!el) throw new Error(`Missing field ${name}`);
  return el;
}

/** A text field's value, trimmed; blank means null. */
export function text(root: ParentNode, name: string): string | null {
  return field<HTMLInputElement | HTMLTextAreaElement>(root, name).value.trim() || null;
}

const GLYPHS: Record<string, number> = {
  "⅛": 1 / 8, "¼": 1 / 4, "⅓": 1 / 3, "⅜": 3 / 8, "½": 1 / 2, "⅝": 5 / 8, "⅔": 2 / 3, "¾": 3 / 4, "⅞": 7 / 8,
};

/** "1.5", "1,5", "1 1/2", "1½", "3/4" → a decimal string; blank → null. */
export function parseQuantity(raw: string, label = "Quantity"): string | null {
  let s = raw.trim().replace(",", ".");
  if (!s) return null;
  let total = 0;
  const glyph = s.slice(-1);
  if (glyph in GLYPHS) {
    total += GLYPHS[glyph];
    s = s.slice(0, -1).trim();
  }
  const m = /^(?:(\d+(?:\.\d+)?)|(?:(\d+)\s+)?(\d+)\/(\d+))?$/.exec(s);
  if (!m || (m[4] && Number(m[4]) === 0)) throw new EditError(`${label} must be a number, like 2, 1.5 or 1 1/2`);
  if (m[1]) total += Number(m[1]);
  if (m[3]) total += Number(m[2] ?? 0) + Number(m[3]) / Number(m[4]);
  // Thirds and the like: enough digits to read back as the same fraction.
  return String(Math.round(total * 10000) / 10000);
}

/** Minutes typed into a field → seconds; blank → null. */
export function parseMinutes(raw: string, label: string): number | null {
  const s = raw.trim();
  if (!s) return null;
  const n = Number(s.replace(",", "."));
  if (!Number.isFinite(n) || n < 0) throw new EditError(`${label} must be a number of minutes`);
  return Math.round(n * 60);
}
