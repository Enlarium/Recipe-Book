// Login page: one shared password. Success sets an HttpOnly session cookie.

import { api } from "../api";
import { $, esc } from "../dom";
import { icon } from "../icons";
import { CATALOG_KINDS } from "../router";

const OWN_ROUTE = new RegExp(`^#/(search|recipe|${CATALOG_KINDS.join("|")})\\b`);

/** Only follow `next` to one of our own hash routes. */
export function safeNext(next: string | null): string {
  return next && OWN_ROUTE.test(next) ? next : "#/search";
}

/** `publicView`: the visitor may also go on without logging in. */
export function mountLogin(
  root: HTMLElement, params: URLSearchParams, publicView: boolean, onSuccess: () => void,
): () => void {
  root.innerHTML = `
    <div class="login-page">
      <form class="login-form">
        <h1>${icon("menu_book", "brand-icon")}Recipe Book</h1>
        <label for="password">Password</label>
        <input id="password" class="text-input" type="password" autocomplete="current-password" required autofocus>
        <button type="submit" class="button primary">Log in</button>
        <p class="error" role="alert"></p>
        ${publicView ? `<a class="login-skip" href="${esc(safeNext(params.get("next")))}">View without logging in</a>` : ""}
      </form>
    </div>`;
  const form = $<HTMLFormElement>(".login-form", root);
  const input = $<HTMLInputElement>("#password", root);
  const error = $(".error", root);
  const button = $<HTMLButtonElement>("button", form);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    button.disabled = true;
    error.textContent = "";
    try {
      const result = await api.login(input.value);
      if (result === "ok") {
        onSuccess();
        location.replace(safeNext(params.get("next"))); // no history entry for the login page
        return;
      }
      error.innerHTML = esc(result);
      input.select();
    } catch (err) {
      error.textContent = `Could not reach the server: ${(err as Error).message}`;
    } finally {
      button.disabled = false;
    }
  });
  input.focus();
  return () => {};
}
