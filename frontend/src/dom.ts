// Small DOM and formatting helpers shared by the views.

import type { Tag } from "./types";

const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

/** Escape text for use inside HTML (element content or a quoted attribute). */
export function esc(value: unknown): string {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ESCAPES[c]);
}

export function $<T extends Element = HTMLElement>(selector: string, root: ParentNode = document): T {
  const el = root.querySelector<T>(selector);
  if (!el) throw new Error(`Missing element ${selector}`);
  return el;
}

export function debounce<A extends unknown[]>(fn: (...args: A) => void, ms: number): (...args: A) => void {
  let timer: number | undefined;
  return (...args: A) => {
    clearTimeout(timer);
    timer = window.setTimeout(() => fn(...args), ms);
  };
}

export function minutes(seconds: number | null | undefined): string | null {
  if (seconds == null) return null;
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m} min`;
  const rest = m % 60;
  return rest ? `${Math.floor(m / 60)} h ${rest} min` : `${m / 60} h`;
}

export function stars(rating: number | null): string {
  return rating ? "★".repeat(rating) + "☆".repeat(5 - rating) : "";
}

const FRACTIONS: [number, string][] = [
  [1 / 8, "⅛"], [1 / 4, "¼"], [1 / 3, "⅓"], [3 / 8, "⅜"], [1 / 2, "½"],
  [5 / 8, "⅝"], [2 / 3, "⅔"], [3 / 4, "¾"], [7 / 8, "⅞"],
];

/** 1.5 → "1½", 0.333 → "⅓", 2.4 → "2.4". */
export function quantity(value: string | number | null): string {
  if (value == null || value === "") return "";
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  const whole = Math.floor(n);
  const frac = n - whole;
  if (frac < 0.01) return String(whole);
  for (const [v, glyph] of FRACTIONS) {
    if (Math.abs(frac - v) < 0.01) return whole ? `${whole}${glyph}` : glyph;
  }
  return String(Math.round(n * 100) / 100);
}

export function initials(name: string): string {
  const words = name.split(/\s+/).filter((w) => /^[\p{L}\p{N}]/u.test(w));
  return words.slice(0, 2).map((w) => w[0].toUpperCase()).join("") || "?";
}

/** Tag category shown in the accent colour on cards and the recipe page. */
const ACCENT_CATEGORY = "Season";

export function tagChips(tags: { name: string; category: string }[]): string {
  return tags
    .map((t) => `<span class="tag${t.category === ACCENT_CATEGORY ? " accent" : ""}" title="${esc(t.category)}">${esc(t.name)}</span>`)
    .join("");
}

/** Preparation + cooking + resting time, or null when none is recorded. */
export function totalSeconds(r: {
  preparation_time_seconds: number | null;
  cooking_time_seconds: number | null;
  resting_time_seconds: number | null;
}): number | null {
  const parts = [r.preparation_time_seconds, r.cooking_time_seconds, r.resting_time_seconds].filter(
    (s): s is number => s != null,
  );
  return parts.length ? parts.reduce((a, b) => a + b, 0) : null;
}

/** Tags of one category as a checklist, children indented under parents. */
export function tagChecklist(tags: Tag[], selected: Set<string>): string {
  if (!tags.length) return `<p class="muted">No tags in this category yet.</p>`;
  const ids = new Set(tags.map((t) => t.id));
  const byParent = new Map<string | null, Tag[]>();
  for (const t of tags) {
    const parent = t.parent_id && ids.has(t.parent_id) ? t.parent_id : null;
    byParent.set(parent, [...(byParent.get(parent) ?? []), t]);
  }
  const render = (parent: string | null, depth: number): string =>
    (byParent.get(parent) ?? [])
      .map(
        (t) => `<label class="check" style="padding-left:calc(var(--g-lg) + ${depth * 1.1}rem)">
          <input type="checkbox" value="${esc(t.id)}" ${selected.has(t.id) ? "checked" : ""}> ${esc(t.name)}
        </label>${render(t.id, depth + 1)}`,
      )
      .join("");
  return render(null, 0);
}
