// A floating panel anchored to a button: tag checklists and cook time on the
// search page, source files and configurations on the recipe page. It closes
// on a click outside, Escape (focus returns to the button), a window resize, or
// when scrolling (the document, or a pane around it) moves its button.

export interface Popover {
  el: HTMLDivElement;
  /** Show `html` next to `anchor`; a second open on the same anchor closes it. */
  toggle(anchor: HTMLElement, html: string, placement?: "below" | "above"): boolean;
  close(): void;
  readonly anchor: HTMLElement | null;
}

export function createPopover(parent: HTMLElement, signal: AbortSignal): Popover {
  const el = document.createElement("div");
  el.className = "popover";
  el.hidden = true;
  parent.append(el);
  let anchor: HTMLElement | null = null;
  let anchorTop = 0;

  const close = () => {
    el.hidden = true;
    anchor?.setAttribute("aria-expanded", "false");
    anchor = null;
  };

  const toggle = (target: HTMLElement, html: string, placement: "below" | "above" = "below") => {
    if (anchor === target) {
      close();
      return false;
    }
    close();
    el.innerHTML = html;
    el.hidden = false;
    anchor = target;
    target.setAttribute("aria-expanded", "true");
    const a = target.getBoundingClientRect();
    anchorTop = a.top;
    el.style.minWidth = `${a.width}px`;
    el.style.left = `${Math.min(a.left, window.innerWidth - el.offsetWidth - 12)}px`;
    if (placement === "below") {
      el.style.top = `${a.bottom + 6}px`;
      el.style.bottom = "";
      el.style.maxHeight = `${Math.max(160, window.innerHeight - a.bottom - 18)}px`;
    } else {
      el.style.top = "";
      el.style.bottom = `${window.innerHeight - a.top + 6}px`;
      el.style.maxHeight = `${Math.max(160, a.top - 18)}px`;
    }
    // Recompute the left edge now that the content decides the width.
    el.style.left = `${Math.max(12, Math.min(a.left, window.innerWidth - el.offsetWidth - 12))}px`;
    return true;
  };

  document.addEventListener("mousedown", (e) => {
    const target = e.target as Node;
    if (!el.hidden && !el.contains(target) && !anchor?.contains(target)) close();
  }, { signal });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !el.hidden) {
      anchor?.focus();
      close();
    }
  }, { signal });
  window.addEventListener("resize", close, { signal });
  window.addEventListener("scroll", () => {
    if (anchor && Math.abs(anchor.getBoundingClientRect().top - anchorTop) > 2) close();
  }, { signal, passive: true, capture: true });

  return {
    el,
    toggle,
    close,
    get anchor() {
      return anchor;
    },
  };
}
