// Whether this visitor may change things, or only look (auth.public_view on the
// server, and not logged in).
//
// Looking only, everything that edits stays on the page, greyed out: buttons and
// tick boxes are `disabled`, the rest is styled by `body.read-only`. This is only
// how the page looks and behaves; the server refuses changes on its own.

import { esc } from "./dom";

let editing = false;

export function canEdit(): boolean {
  return editing;
}

/** Views read this while drawing, so render the page again after a change. */
export function setCanEdit(value: boolean): void {
  editing = value;
  document.body.classList.toggle("read-only", !value);
}

/** The tooltip of a greyed-out control. */
export const LOCKED_HINT = "Log in to edit";

/** Attributes for a button or tick box that edits: its tooltip, or greyed out with the reason. */
export function editAttrs(title = ""): string {
  return canEdit() ? (title ? `title="${esc(title)}"` : "") : `disabled title="${LOCKED_HINT}"`;
}
