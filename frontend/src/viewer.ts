// The source file viewer: a full-window panel over the recipe page.
//
// Images and PDFs are shown by the browser itself. Spreadsheets, Word files and
// text files are downloaded and turned into plain data (cells, paragraphs) by
// ./preview, loaded only when first needed, and drawn here; every bit of text
// goes through esc(), so nothing in a file is ever treated as markup. Anything else offers Download.
//
// Escape, the ✕ button or a click on the dimmed backdrop closes it.

import { api } from "./api";
import { esc } from "./dom";
import { icon } from "./icons";
import type { DocBlock, DocRun, Preview, Sheet, SheetCell, ViewableFile } from "./types";

async function loadPreview(source: ViewableFile): Promise<Preview> {
  const { previewKind, previewResponse } = await import("./preview");
  const kind = previewKind(source.filename, source.content_type);
  if (!kind) throw new Error("There is no preview for this kind of file");
  return previewResponse(await api.assetFile(source.url), kind);
}

type Kind = "image" | "pdf" | "preview" | "none";

const PREVIEW_EXT = /\.(xlsx|xlsm|docx|txt)$/i;

function kindOf(s: ViewableFile): Kind {
  const type = (s.content_type ?? "").toLowerCase();
  const name = s.filename ?? "";
  if (type.startsWith("image/") && type !== "image/svg+xml") return "image";
  if (type === "application/pdf" || /\.pdf$/i.test(name)) return "pdf";
  if (PREVIEW_EXT.test(name) || /spreadsheetml|wordprocessingml|^text\/plain/.test(type)) return "preview";
  if (/\.(jpe?g|png|gif|webp)$/i.test(name)) return "image";
  return "none";
}

/** True when the viewer can show this file (rather than only download it). */
export function canView(s: ViewableFile): boolean {
  return kindOf(s) !== "none";
}

const COLOR = /^#[0-9a-f]{6}$/i;

function columnName(n: number): string {
  let s = "";
  for (n += 1; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
}

function cellHtml(cell: SheetCell, next: SheetCell | null | undefined): string {
  const style: string[] = [];
  if (cell.b) style.push("font-weight:700");
  if (cell.i) style.push("font-style:italic");
  if (cell.u) style.push("text-decoration:underline");
  if (cell.color && COLOR.test(cell.color)) style.push(`color:${cell.color}`);
  if (cell.bg && COLOR.test(cell.bg)) style.push(`background:${cell.bg}`);
  const align = cell.align ?? (cell.num ? "right" : "left");
  style.push(`text-align:${align}`);
  // Like Excel, text runs on over empty cells to its right, and is cut off by a full one.
  const clip = cell.wrap || cell.num || align !== "left" || (next && next.v) || cell.cs;
  const cls = [clip ? "clip" : "", cell.wrap ? "wrap" : "", cell.f ? "formula" : ""].filter(Boolean).join(" ");
  return `<td${cell.rs && cell.rs > 1 ? ` rowspan="${cell.rs}"` : ""}${cell.cs && cell.cs > 1 ? ` colspan="${cell.cs}"` : ""}${
    cls ? ` class="${cls}"` : ""} style="${style.join(";")}"${cell.f ? ` title="${esc(cell.f)}"` : ""}>${
    cell.v ? `<span>${esc(cell.v)}</span>` : ""}</td>`;
}

function sheetHtml(sheet: Sheet): string {
  const cols = sheet.widths;
  const total = cols.reduce((a, b) => a + b, 0) + 40;
  const rows = sheet.rows.map((row, r) => {
    const cells = row.map((cell, c) => (cell === null ? "" : cols[c] === 0 && !cell.cs ? `<td class="clip"></td>` : cellHtml(cell, row[c + 1])));
    return `<tr><th scope="row">${r + 1}</th>${cells.join("")}</tr>`;
  });
  return `
    <table class="sheet" style="width:${total}px">
      <colgroup><col style="width:40px">${cols.map((w) => `<col style="width:${w}px"${w === 0 ? ' class="hidden-col"' : ""}>`).join("")}</colgroup>
      <thead><tr><th></th>${cols.map((_, c) => `<th scope="col">${cols[c] ? columnName(c) : ""}</th>`).join("")}</tr></thead>
      <tbody>${rows.join("")}</tbody>
    </table>
    ${sheet.truncated ? `<p class="viewer-note muted">This sheet is larger than the preview shows. Download it to see everything.</p>` : ""}`;
}

function runsHtml(runs: DocRun[]): string {
  return runs.map((r) => {
    let t = esc(r.t);
    if (r.b) t = `<strong>${t}</strong>`;
    if (r.i) t = `<em>${t}</em>`;
    if (r.u) t = `<u>${t}</u>`;
    return t;
  }).join("");
}

function blocksHtml(blocks: DocBlock[]): string {
  const out: string[] = [];
  for (let i = 0; i < blocks.length; i++) {
    const b = blocks[i];
    if (b.type === "table") {
      out.push(`<table class="doc-table">${b.rows.map((row) =>
        `<tr>${row.map((cell) => `<td>${blocksHtml(cell)}</td>`).join("")}</tr>`).join("")}</table>`);
      continue;
    }
    const align = b.align ? ` style="text-align:${b.align === "center" ? "center" : "right"}"` : "";
    if (b.type === "ul" || b.type === "ol") {
      const items: string[] = [];
      let j = i;
      for (; j < blocks.length && blocks[j].type === b.type; j++) {
        items.push(`<li>${runsHtml((blocks[j] as { runs: DocRun[] }).runs)}</li>`);
      }
      out.push(`<${b.type}>${items.join("")}</${b.type}>`);
      i = j - 1;
    } else if (b.type === "p") {
      out.push(b.runs.length ? `<p${align}>${runsHtml(b.runs)}</p>` : `<p class="blank"></p>`);
    } else {
      const tag = b.type === "title" ? "h1" : b.type === "h1" ? "h2" : b.type === "h2" ? "h3" : "h4";
      out.push(`<${tag}${align}>${runsHtml(b.runs)}</${tag}>`);
    }
  }
  return out.join("");
}

export function openViewer(source: ViewableFile): void {
  const kind = kindOf(source);
  const name = source.filename || source.description || source.source_type || "Source file";
  const dialog = document.createElement("dialog");
  dialog.className = "viewer";
  dialog.setAttribute("aria-label", name);
  dialog.innerHTML = `
    <div class="viewer-bar">
      <div class="viewer-title">
        <span class="viewer-name">${esc(name)}</span>
        ${source.source_type ? `<span class="muted">${esc(source.source_type)}</span>` : ""}
      </div>
      <div class="viewer-tabs" role="tablist" hidden></div>
      <div class="viewer-actions">
        ${kind === "image" ? `<button type="button" class="icon-button small" data-rotate="3" aria-label="Rotate left" title="Rotate left">${icon("rotate_left")}</button>
           <button type="button" class="icon-button small" data-rotate="1" aria-label="Rotate right" title="Rotate right">${icon("rotate_right")}</button>` : ""}
        ${kind === "pdf" || kind === "image" ? `<a class="button small" href="${esc(source.url)}" target="_blank" rel="noopener">${icon("open_in_new")}<span>New tab</span></a>` : ""}
        <a class="button small" href="${esc(source.url)}" download="${esc(source.filename ?? "")}">${icon("download")}<span>Download</span></a>
        <button type="button" class="icon-button small" data-close aria-label="Close">${icon("close")}</button>
      </div>
    </div>
    <div class="viewer-body"></div>`;
  document.body.append(dialog);
  const body = dialog.querySelector<HTMLElement>(".viewer-body")!;
  const tabs = dialog.querySelector<HTMLElement>(".viewer-tabs")!;

  const close = () => dialog.close();
  dialog.addEventListener("close", () => dialog.remove());
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog || (e.target as HTMLElement).closest("[data-close]")) close();
  });
  window.addEventListener("hashchange", close, { once: true });
  dialog.showModal();

  if (kind === "image") {
    // Fits the window; a click shows it full size. Rotate turns it 90° at a time.
    body.innerHTML = `<div class="viewer-center"><img src="${esc(source.url)}" alt="${esc(name)}" title="Click to zoom"></div>`;
    const img = body.querySelector("img")!;
    let turns = 0;
    const fit = () => {
      const sideways = turns % 2 === 1;
      const w = body.clientWidth - 32, h = body.clientHeight - 32;
      img.style.transform = turns ? `rotate(${turns * 90}deg)` : "";
      img.style.maxWidth = img.classList.contains("zoomed") ? "none" : `${sideways ? h : w}px`;
      img.style.maxHeight = img.classList.contains("zoomed") ? "none" : `${sideways ? w : h}px`;
      // A turned image keeps its unturned box: pad so the scroll area matches what is seen.
      const d = sideways ? (img.offsetWidth - img.offsetHeight) / 2 : 0;
      img.style.margin = `${d}px ${-d}px`;
    };
    img.addEventListener("load", fit);
    img.addEventListener("click", (e) => {
      // Keep the clicked spot under the pointer when zooming in.
      const before = img.getBoundingClientRect();
      const fx = (e.clientX - before.left) / before.width, fy = (e.clientY - before.top) / before.height;
      img.classList.toggle("zoomed");
      img.title = img.classList.contains("zoomed") ? "Click to fit" : "Click to zoom";
      fit();
      const after = img.getBoundingClientRect();
      body.scrollLeft += after.left + fx * after.width - e.clientX;
      body.scrollTop += after.top + fy * after.height - e.clientY;
    });
    dialog.querySelectorAll<HTMLElement>("[data-rotate]").forEach((button) => button.addEventListener("click", () => {
      turns = (turns + Number(button.dataset.rotate)) % 4;
      fit();
    }));
    const resize = new ResizeObserver(fit);
    resize.observe(body);
    dialog.addEventListener("close", () => resize.disconnect());
  } else if (kind === "pdf") {
    body.innerHTML = `<iframe class="viewer-frame" src="${esc(source.url)}" title="${esc(name)}"></iframe>`;
  } else if (kind === "none") {
    body.innerHTML = `<p class="viewer-message muted">This kind of file can't be shown here. Use Download to open it.</p>`;
  } else {
    body.innerHTML = `<p class="viewer-message muted">Loading…</p>`;
    loadPreview(source).then((p) => {
      if (!dialog.open) return;
      if (p.kind === "text") {
        body.innerHTML = `<pre class="viewer-text">${esc(p.text)}</pre>${p.truncated ? `<p class="viewer-note muted">Only the start of the file is shown.</p>` : ""}`;
      } else if (p.kind === "document") {
        body.innerHTML = `<article class="viewer-doc">${blocksHtml(p.blocks) || `<p class="muted">This document is empty.</p>`}</article>`;
      } else if (p.sheets.length === 0) {
        body.innerHTML = `<p class="viewer-message muted">This spreadsheet is empty.</p>`;
      } else {
        const show = (i: number) => {
          body.innerHTML = `<div class="sheet-scroll">${sheetHtml(p.sheets[i])}</div>`;
          tabs.querySelectorAll("button").forEach((b, j) => b.setAttribute("aria-selected", String(i === j)));
        };
        if (p.sheets.length > 1) {
          tabs.hidden = false;
          tabs.innerHTML = p.sheets.map((s, i) => `<button type="button" role="tab" class="viewer-tab" data-sheet="${i}">${esc(s.name)}</button>`).join("");
          tabs.addEventListener("click", (e) => {
            const i = (e.target as HTMLElement).closest<HTMLElement>("[data-sheet]")?.dataset.sheet;
            if (i !== undefined) show(Number(i));
          });
        }
        show(Math.min(p.active, p.sheets.length - 1));
      }
    }).catch((err: Error) => {
      if (dialog.open) body.innerHTML = `<p class="viewer-message error">Could not show this file: ${esc(err.message)}</p>`;
    });
  }
}
