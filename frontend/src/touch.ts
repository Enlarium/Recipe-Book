// Phones and narrow windows (the interface/*_mobile mockups).
//
// Below 1024 px the page switches to the single-column layout in styles.css,
// and the document itself scrolls instead of the panes. Views that watch
// scrolling (infinite results) ask `isNarrow()` and listen for `onLayoutChange`.
//
// Editing is opened by right-click (a `contextmenu` event). Android sends one
// for a press-and-hold, iOS never does, so `initLongPress` sends it there: a
// touch held still for LONG_PRESS_MS becomes a `contextmenu` on the element
// under the finger, and the tap that would follow is dropped.

import { canEdit, LOCKED_HINT } from "./access";

const narrow = window.matchMedia("(max-width: 1023px)");
const touchOnly = window.matchMedia("(hover: none) and (pointer: coarse)");

export function isNarrow(): boolean {
  return narrow.matches;
}

/** Run `fn` whenever the page crosses the narrow/wide breakpoint. */
export function onLayoutChange(fn: () => void, signal: AbortSignal): void {
  narrow.addEventListener("change", fn, { signal });
}

/** How to open an editor on this device (or that it takes a login), for hints and tooltips. */
export function editHint(): string {
  if (!canEdit()) return LOCKED_HINT;
  return touchOnly.matches ? "Press and hold to edit" : "Right-click to edit";
}

/** The same, mid-sentence. */
export function editHintLower(): string {
  if (!canEdit()) return "log in to edit";
  return touchOnly.matches ? "press and hold to edit" : "right-click to edit";
}

/** "Click" or "Tap", for hints. */
export function clickWord(): string {
  return touchOnly.matches ? "Tap" : "Click";
}

/** Window scroll used by the narrow layout: bring `el` back to the top if it is above the fold. */
export function revealTop(el: HTMLElement): void {
  if (!isNarrow()) return;
  const header = document.querySelector<HTMLElement>(".topbar")?.offsetHeight ?? 0;
  const top = el.getBoundingClientRect().top - header;
  if (top < 0) window.scrollBy({ top });
}

const LONG_PRESS_MS = 550;
const MOVE_TOLERANCE = 10;

export function initLongPress(): void {
  let timer = 0;
  let start: { x: number; y: number; target: Element } | null = null;
  let fired = false;
  let nativeMenu = false;

  const cancel = () => {
    window.clearTimeout(timer);
    start = null;
  };

  document.addEventListener("touchstart", (e) => {
    cancel();
    fired = false;
    nativeMenu = false;
    if (!canEdit() || e.touches.length !== 1) return;
    const t = e.touches[0];
    const target = e.target instanceof Element ? e.target : null;
    // Typing in a field keeps the system's own press-and-hold (text selection).
    if (!target || target.closest("input, textarea, select, .editor, dialog")) return;
    start = { x: t.clientX, y: t.clientY, target };
    timer = window.setTimeout(() => {
      if (!start || nativeMenu) return;
      fired = true;
      const { x, y, target: el } = start;
      start = null;
      el.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 2 }));
    }, LONG_PRESS_MS);
  }, { passive: true });

  document.addEventListener("touchmove", (e) => {
    if (!start) return;
    const t = e.touches[0];
    if (Math.hypot(t.clientX - start.x, t.clientY - start.y) > MOVE_TOLERANCE) cancel();
  }, { passive: true });

  document.addEventListener("touchcancel", cancel, { passive: true });
  document.addEventListener("touchend", (e) => {
    cancel();
    // The press opened an editor: the tap that ends it must not also check off
    // an ingredient or follow a card's link.
    if (fired && e.cancelable) e.preventDefault();
    fired = false;
  });

  // Android sends its own contextmenu: then ours must not follow it.
  document.addEventListener("contextmenu", (e) => {
    if (e.isTrusted && start) {
      nativeMenu = true;
      window.clearTimeout(timer);
    }
  }, true);
}
