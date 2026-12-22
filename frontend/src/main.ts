// Entry point: checks the session, then renders the page for the current hash.

import { api, onUnauthorized } from "./api";
import { $, esc } from "./dom";
import { initHeader, setActiveTab, setLoggedIn } from "./header";
import { isCatalogKind, parseHash, replaceHash } from "./router";
import { initLongPress } from "./touch";
import { mountCatalog } from "./views/catalog";
import { mountLogin, safeNext } from "./views/login";
import { mountRecipe } from "./views/recipe";
import { mountSearch } from "./views/search";

const view = $("#view");
let unmount: () => void = () => {};
let loggedIn = false;

function render() {
  unmount();
  unmount = () => {};
  window.scrollTo(0, 0); // the narrow layout scrolls the document; each page starts at its top
  const route = parseHash();
  document.body.dataset.view = route.view;
  setActiveTab(route.view);
  if (route.view === "login") {
    unmount = mountLogin(view, route.params, () => {
      loggedIn = true;
      setLoggedIn(true);
    });
  } else if (!loggedIn) {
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
  loggedIn = false;
  setLoggedIn(false);
  const current = parseHash();
  if (current.view === "login") {
    // Already on the login route (e.g. opened #/login directly): just draw it.
    render();
    return;
  }
  const next = location.hash && location.hash !== "#" ? location.hash : "#/search";
  replaceHash(`#/login?${new URLSearchParams({ next })}`);
  render();
}

initHeader();
initLongPress();
onUnauthorized(toLogin);

$("#logout").addEventListener("click", async () => {
  await api.logout();
  toLogin();
});
window.addEventListener("hashchange", render);

async function start() {
  try {
    const session = await api.session();
    if (session === "ok") {
      loggedIn = true;
      setLoggedIn(true);
      if (parseHash().view === "login") location.replace(safeNext(parseHash().params.get("next")));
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
