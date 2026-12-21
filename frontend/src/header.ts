// The top bar: brand, the section tabs, a pill with page info, and Exit (log out).

import { $, esc } from "./dom";
import { icon, type IconName } from "./icons";

export interface HeaderInfo {
  text: string;
  icon?: IconName;
  /** "accent" is the green pill of the recipe page; "neutral" the search page's. */
  tone?: "neutral" | "accent";
  title?: string;
}

export function initHeader(): void {
  $("#brand-icon").outerHTML = icon("menu_book", "brand-icon");
}

/** Highlight the tab for this view; the recipe page belongs to Recipes. */
export function setActiveTab(view: string): void {
  const tab = view === "recipe" ? "search" : view;
  for (const a of document.querySelectorAll<HTMLAnchorElement>(".tabs [data-tab]")) {
    if (a.dataset.tab === tab) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
}

export function setHeaderInfo(info: HeaderInfo | null): void {
  const pill = $("#header-info");
  pill.hidden = !info;
  if (!info) return;
  pill.className = `pill ${info.tone === "accent" ? "pill-accent" : ""}`;
  pill.title = info.title ?? "";
  pill.innerHTML = `${info.icon ? icon(info.icon) : ""}<span>${esc(info.text)}</span>`;
}

export function setLoggedIn(loggedIn: boolean): void {
  $("#logout").hidden = !loggedIn;
}
