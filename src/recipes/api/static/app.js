// Minimal test UI: talks only to the JSON API under /api.
"use strict";

const $ = (sel) => document.querySelector(sel);
const qInput = $("#q");
const state = { q: "", tags: new Set(), selected: null };
let searchSeq = 0;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

async function api(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json();
}

function minutes(sec) {
  if (sec == null) return null;
  const m = Math.round(sec / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60 ? (m % 60) + " min" : ""}`.trim() : `${m} min`;
}

function stars(r) { return r ? "★".repeat(r) + "☆".repeat(5 - r) : ""; }

function chips(tags) {
  return tags.map((t) => `<span class="chip" title="${esc(t.category)}">${esc(t.name)}</span>`).join("");
}

// --- URL state -------------------------------------------------------------

function readUrl() {
  const p = new URLSearchParams(location.search);
  state.q = p.get("q") ?? "";
  state.tags = new Set(p.getAll("tag"));
  state.selected = p.get("recipe");
  qInput.value = state.q;
}

function writeUrl() {
  const p = new URLSearchParams();
  if (state.q) p.set("q", state.q);
  for (const t of state.tags) p.append("tag", t);
  if (state.selected) p.set("recipe", state.selected);
  const qs = p.toString();
  history.replaceState(null, "", qs ? `?${qs}` : location.pathname);
}

// --- Tags ------------------------------------------------------------------

async function loadTags() {
  const el = $("#filters");
  try {
    const categories = (await api("/api/tags")).filter((c) => c.tags.length);
    if (!categories.length) { el.innerHTML = `<p class="meta">No tags yet.</p>`; return; }
    el.innerHTML = categories.map((c) => {
      // Children directly under their parents, indented.
      const byParent = new Map();
      for (const t of c.tags) {
        const k = c.tags.some((p) => p.id === t.parent_id) ? t.parent_id : null;
        if (!byParent.has(k)) byParent.set(k, []);
        byParent.get(k).push(t);
      }
      const render = (parent, depth) => (byParent.get(parent) ?? []).map((t) =>
        `<label style="padding-left:${depth * 1.1}rem">
           <input type="checkbox" value="${esc(t.id)}" ${state.tags.has(t.id) ? "checked" : ""}> ${esc(t.name)}
         </label>` + render(t.id, depth + 1)).join("");
      return `<fieldset title="${esc(c.description)}"><legend>${esc(c.name)}</legend>${render(null, 0)}</fieldset>`;
    }).join("") + `<button id="clear" type="button">Clear tags</button>`;
    el.addEventListener("change", (e) => {
      if (e.target.type !== "checkbox") return;
      e.target.checked ? state.tags.add(e.target.value) : state.tags.delete(e.target.value);
      search();
    });
    $("#clear").addEventListener("click", () => {
      state.tags.clear();
      el.querySelectorAll("input[type=checkbox]").forEach((cb) => (cb.checked = false));
      search();
    });
  } catch (err) {
    el.innerHTML = `<p class="error">Could not load tags: ${esc(err.message)}</p>`;
  }
}

// --- Search ----------------------------------------------------------------

async function search() {
  writeUrl();
  const seq = ++searchSeq;
  const p = new URLSearchParams();
  if (state.q) p.set("q", state.q);
  for (const t of state.tags) p.append("tag", t);
  $("#status").textContent = "Searching…";
  try {
    const recipes = await api(`/api/recipes?${p}`);
    if (seq !== searchSeq) return; // a newer search is in flight
    $("#status").textContent = `${recipes.length} recipe${recipes.length === 1 ? "" : "s"}`;
    $("#list").innerHTML = recipes.map((r) => `
      <li data-id="${esc(r.id)}" class="${r.id === state.selected ? "selected" : ""}">
        <div class="name">${esc(r.name)}</div>
        <div class="meta">${stars(r.rating)} ${esc(r.description ?? "")}</div>
        <div>${chips(r.tags)}</div>
      </li>`).join("");
  } catch (err) {
    if (seq === searchSeq) $("#status").innerHTML = `<span class="error">Search failed: ${esc(err.message)}</span>`;
  }
}

let debounce;
qInput.addEventListener("input", () => {
  clearTimeout(debounce);
  debounce = setTimeout(() => { state.q = qInput.value.trim(); search(); }, 250);
});

$("#list").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-id]");
  if (!li) return;
  document.querySelectorAll("#list li.selected").forEach((x) => x.classList.remove("selected"));
  li.classList.add("selected");
  state.selected = li.dataset.id;
  writeUrl();
  showDetail(state.selected);
});

// --- Detail ----------------------------------------------------------------

function optionText(o) {
  const amount = [o.quantity != null ? Number(o.quantity) : null, o.unit].filter((x) => x != null).join(" ");
  const extra = [o.preparation, o.notes].filter(Boolean).join("; ");
  return { amount, text: esc(o.ingredient) + (extra ? `, <span class="sub">${esc(extra)}</span>` : "") };
}

async function showDetail(id) {
  const el = $("#detail");
  el.innerHTML = `<p class="meta">Loading…</p>`;
  try {
    const r = await api(`/api/recipes/${encodeURIComponent(id)}`);
    const times = [["Prep", r.preparation_time_seconds], ["Cook", r.cooking_time_seconds], ["Rest", r.resting_time_seconds]]
      .filter(([, s]) => s != null).map(([k, s]) => `${k}: ${minutes(s)}`).join(" · ");
    const configs = r.configurations.map((c) => `
      <h3>${esc(c.name)}${c.is_default ? ' <span class="chip">default</span>' : ""}
        ${c.servings != null ? `<span class="meta">(${Number(c.servings)} servings)</span>` : ""}</h3>
      ${c.description ? `<p>${esc(c.description)}</p>` : ""}
      <table>${c.ingredients.map((line) => {
        const d = optionText(line);
        const subs = line.substitutions.map((s) => { const o = optionText(s); return `${esc(o.amount)} ${o.text}`; });
        return `<tr><td class="qty">${esc(d.amount)}</td><td>${d.text}
          ${line.line_notes ? `<div class="sub">${esc(line.line_notes)}</div>` : ""}
          ${subs.length ? `<div class="sub">or: ${subs.join("; or ")}</div>` : ""}</td></tr>`;
      }).join("")}</table>`).join("");
    el.innerHTML = `
      <h2>${esc(r.name)}</h2>
      <div class="meta">${stars(r.rating)} ${esc(times)}</div>
      <div>${chips(r.tags)}</div>
      ${r.description ? `<p>${esc(r.description)}</p>` : ""}
      ${configs || `<p class="meta">No ingredient lists.</p>`}
      ${r.instructions.length ? `<h3>Instructions</h3><ol>${r.instructions.map((i) => `<li>${esc(i)}</li>`).join("")}</ol>` : ""}
      ${r.notes ? `<h3>Notes</h3><p>${esc(r.notes)}</p>` : ""}`;
  } catch (err) {
    el.innerHTML = `<p class="error">Could not load recipe: ${esc(err.message)}</p>`;
  }
}

// --- Start -----------------------------------------------------------------

readUrl();
loadTags();
search();
if (state.selected) showDetail(state.selected);
