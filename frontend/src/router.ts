// Hash routes: #/search?<filters>, #/recipe/<id>?config=<id>, #/login?next=<hash>,
// and the list tabs #/<kind>?q=&sort= (kind: categories, seasons, equipment,
// ingredients, units, files).
// Filter edits replace the current history entry; opening a recipe pushes one,
// so the header's back/forward arrows move between pages, not keystrokes.

/** The list tabs, in the order the header shows them. */
export const CATALOG_KINDS = ["categories", "seasons", "equipment", "ingredients", "units", "files"] as const;
export type CatalogKind = (typeof CATALOG_KINDS)[number];

export function isCatalogKind(value: string): value is CatalogKind {
  return (CATALOG_KINDS as readonly string[]).includes(value);
}

export type Route =
  | { view: "search"; params: URLSearchParams }
  | { view: CatalogKind; params: URLSearchParams }
  | { view: "recipe"; id: string; params: URLSearchParams }
  | { view: "login"; params: URLSearchParams };

export function parseHash(hash: string = location.hash): Route {
  const raw = hash.replace(/^#\/?/, "");
  const [path, query = ""] = raw.split("?", 2);
  const params = new URLSearchParams(query);
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "recipe" && parts[1]) return { view: "recipe", id: parts[1], params };
  if (parts[0] === "login") return { view: "login", params };
  if (parts[0] && isCatalogKind(parts[0])) return { view: parts[0], params };
  return { view: "search", params };
}

export function searchHash(params: URLSearchParams): string {
  const qs = params.toString();
  return qs ? `#/search?${qs}` : "#/search";
}

export function listHash(kind: CatalogKind, params?: URLSearchParams): string {
  const qs = params?.toString();
  return qs ? `#/${kind}?${qs}` : `#/${kind}`;
}

export function recipeHash(id: string, params?: URLSearchParams): string {
  const qs = params?.toString();
  return `#/recipe/${encodeURIComponent(id)}${qs ? `?${qs}` : ""}`;
}

/** Go to a new page (adds a history entry and re-renders). */
export function navigate(hash: string): void {
  if (location.hash === hash) window.dispatchEvent(new HashChangeEvent("hashchange"));
  else location.hash = hash;
}

/** Record the current page's state in the URL without re-rendering. */
export function replaceHash(hash: string): void {
  history.replaceState(history.state, "", hash);
}
