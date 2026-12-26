// The top bar: brand, the section tabs, a pill with page info, and Exit (log out)
// or, when looking around without the password, Log in.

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
