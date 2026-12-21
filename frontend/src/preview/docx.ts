// Word documents (.docx) as plain data for the viewer: title and headings,
// paragraphs, bulleted and numbered lists, bold/italic/underline, centred and
// right-aligned text, and tables. Pictures and page layout are left out.

import type { DocBlock, DocRun } from "../types";
import { child, children, parseXml, type XmlNode } from "./xml";
import type { Zip } from "./zip";

function on(node: XmlNode | undefined): boolean {
  if (!node) return false;
  const v = node.attrs.val;
  return v === undefined || v === "1" || v === "true" || v === "on";
}

function runText(r: XmlNode): string {
  let s = "";
  for (const c of r.children) {
    if (c.name === "t") s += c.text;
    else if (c.name === "tab" || c.name === "ptab") s += "\t";
    else if (c.name === "cr") s += "\n";
    else if (c.name === "br") s += (c.attrs.type ?? "textWrapping") === "textWrapping" ? "\n" : "";
    else if (c.name === "noBreakHyphen") s += "-";
  }
  return s;
}

function runs(p: XmlNode): DocRun[] {
  const out: DocRun[] = [];
  for (const r of children(p, "r")) {
    const t = runText(r);
    if (!t) continue;
    const rPr = child(r, "rPr");
    const item: DocRun = { t };
    if (on(child(rPr, "b"))) item.b = true;
    if (on(child(rPr, "i"))) item.i = true;
    const u = child(rPr, "u");
    if (u && u.attrs.val !== undefined && u.attrs.val !== "none") item.u = true;
    const prev = out[out.length - 1];
    if (prev && !!prev.b === !!item.b && !!prev.i === !!item.i && !!prev.u === !!item.u) prev.t += t;
    else out.push(item);
  }
  return out;
}

/** ``"numId,ilvl" -> numFmt`` ("bullet", "decimal", ...) from the numbering part. */
function listFormats(root: XmlNode | null): Map<string, string> {
  const out = new Map<string, string>();
  if (!root) return out;
  const abstract = new Map<string, Map<string, string>>();
  for (const a of children(root, "abstractNum")) {
    const levels = new Map<string, string>();
    for (const lvl of children(a, "lvl")) levels.set(lvl.attrs.ilvl ?? "", child(lvl, "numFmt")?.attrs.val ?? "decimal");
    abstract.set(a.attrs.abstractNumId ?? "", levels);
  }
  for (const num of children(root, "num")) {
    const ref = child(num, "abstractNumId")?.attrs.val;
    for (const [ilvl, fmt] of abstract.get(ref ?? "") ?? []) out.set(`${num.attrs.numId},${ilvl}`, fmt);
  }
  return out;
}

interface Context {
  styles: Map<string, string>;
  defaultStyle: string;
  formats: Map<string, string>;
}

function listKind(pPr: XmlNode | undefined, style: string, ctx: Context): "ul" | "ol" | null {
  const numPr = child(pPr, "numPr");
  const numId = child(numPr, "numId")?.attrs.val;
  if (numPr && numId !== undefined) {
    const ilvl = child(numPr, "ilvl")?.attrs.val ?? "0";
    const fmt = ctx.formats.get(`${numId},${ilvl}`);
    if (fmt !== undefined) return fmt === "bullet" || fmt === "none" ? "ul" : "ol";
    return style.includes("number") ? "ol" : "ul";
  }
  if (style.startsWith("list")) return style.includes("number") ? "ol" : "ul";
  return null;
}

function paragraph(p: XmlNode, ctx: Context): DocBlock {
  const items = runs(p);
  if (!items.length) return { type: "p", runs: [] }; // keeps blank lines between sections
  const pPr = child(p, "pPr");
  const styleId = child(pPr, "pStyle")?.attrs.val;
  const style = ((styleId !== undefined ? ctx.styles.get(styleId) : undefined) ?? ctx.defaultStyle).toLowerCase();
  let type: Exclude<DocBlock["type"], "table">;
  const heading = /^heading (\d)/.exec(style);
  if (style === "title") type = "title";
  else if (heading) type = `h${Math.min(Number(heading[1]), 4)}` as "h1";
  else type = listKind(pPr, style, ctx) ?? "p";
  const block: DocBlock = { type, runs: items };
  const jc = child(pPr, "jc")?.attrs.val;
  if (jc === "center" || jc === "right") block.align = jc;
  return block;
}

function table(tbl: XmlNode, ctx: Context): DocBlock {
  const rows: DocBlock[][][] = [];
  let above: XmlNode[] = []; // the tc covering each grid column in the previous row
  for (const tr of children(tbl, "tr")) {
    const cells: DocBlock[][] = [];
    const seen = new Set<XmlNode>();
    const grid: XmlNode[] = [];
    for (const tc of children(tr, "tc")) {
      const tcPr = child(tc, "tcPr");
      const span = Math.max(1, Number(child(tcPr, "gridSpan")?.attrs.val) || 1);
      const vMerge = child(tcPr, "vMerge");
      // A continued vertical merge shows the content of the cell it continues (as python-docx did).
      const source = vMerge && (vMerge.attrs.val ?? "continue") === "continue" ? above[grid.length] ?? tc : tc;
      for (let k = 0; k < span; k++) grid.push(source);
      if (seen.has(source)) continue;
      seen.add(source);
      cells.push(children(source, "p").map((p) => paragraph(p, ctx)));
    }
    above = grid;
    rows.push(cells);
  }
  return { type: "table", rows };
}

export async function documentPreview(zip: Zip): Promise<{ kind: "document"; blocks: DocBlock[] }> {
  const xml = await zip.text("word/document.xml");
  if (!xml) throw new Error("no document part");
  const stylesXml = await zip.text("word/styles.xml");
  const numberingXml = await zip.text("word/numbering.xml");
  const styles = new Map<string, string>();
  let defaultStyle = "Normal";
  for (const s of stylesXml ? children(parseXml(stylesXml), "style") : []) {
    if (s.attrs.type !== "paragraph" || s.attrs.styleId === undefined) continue;
    const name = child(s, "name")?.attrs.val ?? "";
    styles.set(s.attrs.styleId, name);
    if (s.attrs.default === "1" || s.attrs.default === "true") defaultStyle = name;
  }
  const ctx: Context = { styles, defaultStyle, formats: listFormats(numberingXml ? parseXml(numberingXml) : null) };
  const body = child(parseXml(xml), "body");
  const blocks: DocBlock[] = [];
  for (const item of body?.children ?? []) {
    if (item.name === "p") blocks.push(paragraph(item, ctx));
    else if (item.name === "tbl") blocks.push(table(item, ctx));
  }
  while (blocks.length) {
    const last = blocks[blocks.length - 1];
    if (last.type !== "p" || last.runs.length) break;
    blocks.pop();
  }
  return { kind: "document", blocks };
}
