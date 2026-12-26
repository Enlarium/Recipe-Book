// Entry point: checks the session, then renders the page for the current hash.

import { canEdit, setCanEdit } from "./access";
import { api, onUnauthorized } from "./api";
import { $, esc } from "./dom";
import { initHeader, setActiveTab, setSessionButtons } from "./header";
import { isCatalogKind, navigate, parseHash, replaceHash } from "./router";
import { initLongPress } from "./touch";
import { mountCatalog } from "./views/catalog";
import { mountLogin, safeNext } from "./views/login";
import { mountRecipe } from "./views/recipe";
import { mountSearch } from "./views/search";

const view = $("#view");
let unmount: () => void = () => {};
/** The server lets anyone look; only changes need the password. */
let publicView = false;

function render() {
  unmount();
  unmount = () => {};
  window.scrollTo(0, 0); // the narrow layout scrolls the document; each page starts at its top
  const route = parseHash();
  document.body.dataset.view = route.view;
  setActiveTab(route.view);
  setSessionButtons(route.view === "login" ? null : canEdit() ? "exit" : publicView ? "login" : null);
  if (route.view === "login") {
    unmount = mountLogin(view, route.params, publicView, () => setCanEdit(true));
  } else if (!canEdit() && !publicView) {
    toLogin();
  } else if (route.view === "recipe") {
    unmount = mountRecipe(view, route.id, route.params);
  } else if (isCatalogKind(route.view)) {
    unmount = mountCatalog(view, route.view, route.params);
  } else {
    unmount = mountSearch(view, route.params);
  }
}

/** Show the login page, remembering where to return afterwards. */
function toLogin() {
  setCanEdit(false);
  const current = parseHash();
  if (current.view === "login") {
    // Already on the login route (e.g. opened #/login directly): just draw it.
    render();
    return;
  }
  replaceHash(loginHash());
  render();
}

function loginHash(): string {
  const next = location.hash && location.hash !== "#" ? location.hash : "#/search";
  return `#/login?${new URLSearchParams({ next })}`;
}

initHeader();
initLongPress();
onUnauthorized(toLogin);

$("#logout").addEventListener("click", async () => {
  await api.logout();
  if (publicView) {
    setCanEdit(false);
    render(); // the same page, now only to look at
  } else {
    toLogin();
  }
});
$("#login").addEventListener("click", () => navigate(loginHash()));
window.addEventListener("hashchange", render);

async function start() {
  try {
    const session = await api.session();
    if (typeof session === "object") {
      publicView = session.public_view;
      setCanEdit(session.can_edit);
      if (canEdit() && parseHash().view === "login") location.replace(safeNext(parseHash().params.get("next")));
      else render();
    } else if (session === "login") {
      toLogin();
    } else {
      view.innerHTML = `<p class="error center">${esc(session)}</p>`;
    }
  } catch (err) {
    view.innerHTML = `<p class="error center">Could not reach the server: ${esc((err as Error).message)}</p>`;
  }
}

void start();
