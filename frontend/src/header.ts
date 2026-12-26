// The top bar: brand, the section tabs, a pill with page info, the light/dark
// toggle, and Exit (log out) or, when looking around without the password, Log in.

import { $, esc } from "./dom";
import { icon, type IconName } from "./icons";

export interface HeaderInfo {
  text: string;
  /** A shorter text for the narrow (phone) header, where the pill shares a row with the brand. */
  short?: string;
  icon?: IconName;
  /** "accent" is the green pill of the recipe page; "neutral" the search page's. */
  tone?: "neutral" | "accent";
  title?: string;
}

export function initHeader(): void {
  $("#brand-icon").outerHTML = icon("menu_book", "brand-icon");
  initThemeToggle();
}

type Theme = "light" | "dark";
const THEME_KEY = "theme"; // the same key as in theme.ts, which sets the theme on load

function savedTheme(): Theme | null {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    return saved === "light" || saved === "dark" ? saved : null;
  } catch {
    return null; // storage is blocked
  }
}

/** The page follows the system setting until the button is first clicked; then that choice wins. */
function initThemeToggle(): void {
  const root = document.documentElement;
  const button = $("#theme-toggle");
  const system = matchMedia("(prefers-color-scheme: dark)");
  let chosen = savedTheme() !== null;

  const show = (theme: Theme) => {
    root.dataset.theme = theme;
    const other = theme === "dark" ? "light" : "dark";
    button.innerHTML = icon(`${other}_mode`);
    button.title = `Switch to ${other} mode`;
    button.setAttribute("aria-label", button.title);
  };
  show(root.dataset.theme === "dark" ? "dark" : "light");

  button.addEventListener("click", () => {
    const theme = root.dataset.theme === "dark" ? "light" : "dark";
    chosen = true;
    show(theme);
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      // Storage is blocked: the choice lasts until the page is reloaded.
    }
  });
  system.addEventListener("change", () => {
    if (!chosen) show(system.matches ? "dark" : "light");
  });
}

/** Highlight the tab for this view; the recipe page belongs to Recipes. */
export function setActiveTab(view: string): void {
  const tab = view === "recipe" ? "search" : view;
  for (const a of document.querySelectorAll<HTMLAnchorElement>(".tabs [data-tab]")) {
    if (a.dataset.tab === tab) {
      a.setAttribute("aria-current", "page");
      // Narrow screens scroll the tabs sideways: keep the current one in view.
      const tabs = a.parentElement!;
      const box = tabs.getBoundingClientRect();
      const r = a.getBoundingClientRect();
      if (r.right > box.right || r.left < box.left) tabs.scrollLeft += r.left - box.left - (box.width - r.width) / 2;
    } else {
      a.removeAttribute("aria-current");
    }
  }
}

export function setHeaderInfo(info: HeaderInfo | null): void {
  const pill = $("#header-info");
  pill.hidden = !info;
  if (!info) return;
  pill.className = `pill ${info.tone === "accent" ? "pill-accent" : ""}`;
  pill.title = info.title ?? "";
  const short = info.short && info.short !== info.text
    ? `<span class="pill-long">${esc(info.text)}</span><span class="pill-short">${esc(info.short)}</span>`
    : `<span>${esc(info.text)}</span>`;
  pill.innerHTML = `${info.icon ? icon(info.icon) : ""}${short}`;
}

/** Exit for someone logged in, Log in for someone only looking, nothing on the login page. */
export function setSessionButtons(show: "exit" | "login" | null): void {
  $("#logout").hidden = show !== "exit";
  $("#login").hidden = show !== "login";
}
