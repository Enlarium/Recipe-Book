// Spreadsheets (.xlsx, .xlsm) as plain data for the viewer: the grid with
// column widths, merged cells, bold/italic/underline, alignment and simple
// colours. Values are shown as Excel last calculated them; a formula Excel
// never calculated shows as its text. Charts, pictures and conditional
// formatting are left out.

import type { Sheet, SheetCell } from "../types";
import { child, children, parseXml, type XmlNode } from "./xml";
import type { Zip } from "./zip";

export const MAX_ROWS = 1000;
export const MAX_COLS = 60;

// --- Number formats ---------------------------------------------------------------------

const BUILTIN_FORMATS: Record<number, string> = {
  0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00",
  5: '"$"#,##0_);("$"#,##0)', 6: '"$"#,##0_);[Red]("$"#,##0)',
  7: '"$"#,##0.00_);("$"#,##0.00)', 8: '"$"#,##0.00_);[Red]("$"#,##0.00)',
  9: "0%", 10: "0.00%", 11: "0.00E+00", 12: "# ?/?", 13: "# ??/??",
  14: "mm-dd-yy", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM", 19: "h:mm:ss AM/PM",
  20: "h:mm", 21: "h:mm:ss", 22: "m/d/yy h:mm",
  37: "#,##0_);(#,##0)", 38: "#,##0_);[Red](#,##0)", 39: "#,##0.00_);(#,##0.00)", 40: "#,##0.00_);[Red](#,##0.00)",
  41: '_(* #,##0_);_(* \\(#,##0\\);_(* "-"_);_(@_)', 42: '_("$"* #,##0_);_("$"* \\(#,##0\\);_("$"* "-"_);_(@_)',
  43: '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)', 44: '_("$"* #,##0.00_)_("$"* \\(#,##0.00\\)_("$"* "-"??_)_(@_)',
  45: "mm:ss", 46: "[h]:mm:ss", 47: "mmss.0", 48: "##0.0E+0", 49: "@",
};

const STRIP = /".*?"|\[(?!hh?\]|mm?\]|ss?\])[^\]]*\]/g;
const TIMEDELTA = /\[hh?\](:mm(:ss(\.0*)?)?)?|\[mm?\](:ss(\.0*)?)?|\[ss?\](\.0*)?/i;

export function isDateFormat(fmt: string): boolean {
  return /(?<![_\\])[dmhysDMHYS]/.test(fmt.split(";")[0].replace(STRIP, ""));
}

function isTimedeltaFormat(fmt: string): boolean {
  return TIMEDELTA.test(fmt.split(";")[0]);
}

/** Python's round(): halves go to the even neighbour. */
function roundHalfEven(x: number): number {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

function groupThousands(digits: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

/** ``x`` with ``places`` decimals, rounding exact ties to even like Python's format(). */
export function toFixedEven(x: number, places: number): string {
  let s = x.toFixed(places);
  const exact = x.toFixed(Math.min(100, places + 40));
  const tail = exact.slice(exact.length - 40);
  if (/^50*$/.test(tail)) {
    // An exact tie: toFixed rounded away from zero; Python keeps the even digit.
    const kept = exact.slice(0, exact.length - 40);
    const last = Number(kept.replace(/\D/g, "").slice(-1));
    if (last % 2 === 0) s = kept.endsWith(".") ? kept.slice(0, -1) : kept;
  }
  if ((x < 0 || Object.is(x, -0)) && !s.startsWith("-")) s = "-" + s;
  return s;
}

function fixedWithCommas(x: number, places: number, commas: boolean): string {
  const s = toFixedEven(x, places);
  if (!commas) return s;
  const neg = s.startsWith("-");
  const [int, frac] = (neg ? s.slice(1) : s).split(".");
  return (neg ? "-" : "") + groupThousands(int) + (frac !== undefined ? "." + frac : "");
}

function bigIntText(x: number): string {
  return Number.isSafeInteger(x) ? String(x) : BigInt(x).toString();
}

/** Python's format(x, ".6g"). */
export function sixSignificant(x: number): string {
  if (x === 0) return Object.is(x, -0) ? "-0" : "0";
  const [mantissa, expText] = x.toExponential(5).split("e");
  const exp = Number(expText);
  if (exp < -4 || exp >= 6) {
    const m = mantissa.replace(/\.?0+$/, "");
    return `${m}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  }
  return toFixedEven(x, Math.max(0, 5 - exp)).replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
}

/** Python's repr() of a float, for values too large for .6g. */
function floatRepr(x: number): string {
  const s = String(x);
  if (!/e/.test(s)) return /\./.test(s) ? s : s + ".0";
  const [m, e] = s.split("e");
  const exp = Number(e);
  return `${m}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
}

export function formatNumber(value: number, isInt: boolean, fmt: string): string {
  fmt = fmt || "General";
  const percent = fmt.includes("%");
  if (percent) value = value * 100;
  const decimals = /0\.(0+)/.exec(fmt);
  let text: string;
  if (decimals) {
    text = fixedWithCommas(value, decimals[1].length, fmt.includes(","));
  } else if (fmt !== "General" && /^[#,]*0$/.test(fmt.split(";")[0].replace(/%/g, ""))) {
    const r = roundHalfEven(value);
    text = fmt.includes(",") ? groupThousands(bigIntText(Math.abs(r))).replace(/^/, r < 0 ? "-" : "") : bigIntText(r);
  } else if ((isInt && !percent) || Number.isInteger(value)) {
    text = bigIntText(Math.trunc(value));
  } else {
    text = Math.abs(value) < 1e15 ? sixSignificant(value) : floatRepr(value);
  }
  return text + (percent ? "%" : "");
}

// --- Dates --------------------------------------------------------------------------------

const DAY_MS = 86_400_000;
const pad = (n: number, w = 2) => String(n).padStart(w, "0");

function timeText(ms: number): string {
  const h = Math.floor(ms / 3_600_000), m = Math.floor(ms / 60_000) % 60, s = Math.floor(ms / 1000) % 60;
  const frac = ms % 1000;
  return `${pad(h)}:${pad(m)}:${pad(s)}${frac ? "." + pad(frac, 3) + "000" : ""}`;
}

/** An Excel serial date as the viewer shows it (like the old server: ISO dates). */
export function formatSerial(value: number, fmt: string, date1904: boolean): string {
  if (isTimedeltaFormat(fmt)) {
    // Python's str(timedelta): "1 day, 2:03:04".
    let ms = Math.round(value * DAY_MS);
    const days = Math.floor(ms / DAY_MS);
    ms -= days * DAY_MS;
    const h = Math.floor(ms / 3_600_000), m = Math.floor(ms / 60_000) % 60, s = Math.floor(ms / 1000) % 60;
    const frac = ms % 1000;
    const clock = `${h}:${pad(m)}:${pad(s)}${frac ? "." + pad(frac, 3) + "000" : ""}`;
    return days ? `${days} day${Math.abs(days) === 1 ? "" : "s"}, ${clock}` : clock;
  }
  const day = Math.floor(value);
  const diff = Math.round((value - day) * DAY_MS);
  if (value >= 0 && value < 1 && diff < DAY_MS) return timeText(diff);
  let d = day;
  if (!date1904 && value > 0 && value < 60) d += 1;
  const epoch = date1904 ? Date.UTC(1904, 0, 1) : Date.UTC(1899, 11, 30);
  const t = new Date(epoch + d * DAY_MS + diff);
  if (Number.isNaN(t.getTime()) || t.getUTCFullYear() < 1 || t.getUTCFullYear() > 9999) return "#VALUE!";
  const date = `${pad(t.getUTCFullYear(), 4)}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
  return t.getUTCHours() || t.getUTCMinutes() ? `${date} ${pad(t.getUTCHours())}:${pad(t.getUTCMinutes())}` : date;
}

// --- Cell references --------------------------------------------------------------------

export function columnNumber(letters: string): number {
  let n = 0;
  for (const ch of letters.toUpperCase()) n = n * 26 + (ch.charCodeAt(0) - 64);
  return n;
}

function columnLetters(n: number): string {
  let s = "";
  for (; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
}

function parseRef(ref: string): [number, number] | null {
  const m = /^\$?([A-Za-z]{1,3})\$?(\d+)$/.exec(ref.trim());
  return m ? [Number(m[2]), columnNumber(m[1])] : null;
}

// Cell references, column ranges (A:C) and row ranges (1:3) outside string literals and
// quoted sheet names; refs are only moved when not anchored with $.
const REF = /("(?:[^"]|"")*"|'(?:[^']|'')*')|(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\w(])|(\$?)([A-Z]{1,3}):(\$?)([A-Z]{1,3})(?![\w(])|(\$?)(\d+):(\$?)(\d+)(?![\w(])/g;

/** A shared formula written for ``from`` as it reads in cell ``to``. */
export function translateFormula(formula: string, from: [number, number], to: [number, number]): string {
  const dr = to[0] - from[0], dc = to[1] - from[1];
  const col = (abs: string, letters: string) => abs ? abs + letters : columnLetters(Math.max(1, columnNumber(letters) + dc));
  const row = (abs: string, digits: string) => abs ? abs + digits : String(Math.max(1, Number(digits) + dr));
  return formula.replace(REF, (whole, quoted, ca, cl, ra, rd, c1a, c1, c2a, c2, r1a, r1, r2a, r2, offset: number) => {
    if (quoted) return whole;
    const before = formula[offset - 1] ?? "";
    if (/[\w.]/.test(before)) return whole; // part of a name, e.g. LOG10 or Sheet1.A1
    if (cl !== undefined) return col(ca, cl) + row(ra, rd);
    if (c1 !== undefined) return `${col(c1a, c1)}:${col(c2a, c2)}`;
    return `${row(r1a, r1)}:${row(r2a, r2)}`;
  });
}

// --- Styles ----------------------------------------------------------------------------

interface Style {
  numFmt: string;
  isDate: boolean;
  /** openpyxl's has_style: the cell's style differs from the workbook default. */
  styled: boolean;
  b?: boolean;
  i?: boolean;
  u?: boolean;
  color?: string;
  bg?: string;
  align?: "left" | "center" | "right";
  wrap?: boolean;
}

const PLAIN: Style = { numFmt: "General", isDate: false, styled: false };

/** An on/off attribute that is present and on ("1" or "true"). */
function flag(node: XmlNode | undefined, attr: string): boolean {
  const v = node?.attrs[attr];
  return v === "1" || v === "true";
}

/** A toggle element such as <b/>: on when present, unless val says off. */
function truthy(node: XmlNode | undefined, attr = "val"): boolean {
  if (!node) return false;
  const v = node.attrs[attr];
  return v === undefined || v === "1" || v === "true";
}

function rgb(node: XmlNode | undefined): string | undefined {
  if (!node || "indexed" in node.attrs || "theme" in node.attrs || "auto" in node.attrs) return undefined;
  const v = node.attrs.rgb;
  return v && /^[0-9A-Fa-f]{8}$/.test(v) && v.slice(0, 2) !== "00" ? "#" + v.slice(2).toLowerCase() : undefined;
}

function readStyles(xml: string | null): Style[] {
  if (!xml) return [];
  const root = parseXml(xml);
  const custom = new Map<number, string>();
  for (const f of children(child(root, "numFmts"), "numFmt")) custom.set(Number(f.attrs.numFmtId), f.attrs.formatCode ?? "");
  const fonts = children(child(root, "fonts"), "font");
  const fills = children(child(root, "fills"), "fill");
  return children(child(root, "cellXfs"), "xf").map((xf) => {
    const a = xf.attrs;
    const numId = Number(a.numFmtId ?? 0);
    const numFmt = custom.get(numId) ?? (numId < 164 ? BUILTIN_FORMATS[numId] : undefined) ?? "General";
    const font = fonts[Number(a.fontId ?? 0)];
    const pattern = child(fills[Number(a.fillId ?? 0)], "patternFill");
    const alignment = child(xf, "alignment");
    const protection = child(xf, "protection");
    const style: Style = {
      numFmt,
      isDate: isDateFormat(numFmt),
      styled: [a.fontId, a.fillId, a.borderId, a.xfId].some((v) => v !== undefined && v !== "0")
        || numId !== 0 || (alignment !== undefined && Object.keys(alignment.attrs).length > 0)
        || (protection !== undefined && Object.keys(protection.attrs).length > 0)
        || a.pivotButton === "1" || a.quotePrefix === "1",
    };
    if (truthy(child(font, "b"))) style.b = true;
    if (truthy(child(font, "i"))) style.i = true;
    if (child(font, "u")) style.u = true;
    const color = rgb(child(font, "color"));
    if (color) style.color = color;
    const bg = pattern?.attrs.patternType === "solid" ? rgb(child(pattern, "fgColor")) : undefined;
    if (bg) style.bg = bg;
    const h = alignment?.attrs.horizontal;
    if (h === "left" || h === "center" || h === "right") style.align = h;
    else if (h === "centerContinuous") style.align = "center";
    if (flag(alignment, "wrapText")) style.wrap = true;
    return style;
  });
}

// --- Strings ----------------------------------------------------------------------------

function richText(node: XmlNode): string {
  // Plain <t>, or the <t> of each <r> run; phonetic hints (<rPh>) are left out.
  let s = child(node, "t")?.text ?? "";
  for (const r of children(node, "r")) s += child(r, "t")?.text ?? "";
  return s;
}

function readSharedStrings(xml: string | null): string[] {
  if (!xml) return [];
  return children(parseXml(xml), "si").map((si) => richText(si).replaceAll("x005F_", ""));
}

// --- Sheets -----------------------------------------------------------------------------

interface Cell {
  /** The text to show, or null when the cell has no value. */
  value: string | null;
  num: boolean;
  formula?: string;
  style: Style;
}

function readCells(root: XmlNode, strings: string[], styles: Style[], date1904: boolean): Map<string, Cell> {
  const cells = new Map<string, Cell>();
  const shared = new Map<string, { formula: string; at: [number, number] }>();
  let rowNo = 0;
  for (const row of children(child(root, "sheetData"), "row")) {
    rowNo = row.attrs.r ? Math.trunc(Number(row.attrs.r)) : rowNo + 1;
    let colNo = 0;
    for (const c of children(row, "c")) {
      let r = rowNo;
      const pos = c.attrs.r ? parseRef(c.attrs.r) : null;
      if (pos) [r, colNo] = pos;
      else colNo += 1;
      const style = styles[Number(c.attrs.s ?? 0)] ?? PLAIN;
      const type = c.attrs.t ?? "n";
      const v = child(c, "v")?.text || null;
      let value: string | null = null;
      let num = false;
      let isString = false;
      if (type === "inlineStr") {
        const is = child(c, "is");
        if (is) {
          value = richText(is);
          isString = true;
        }
      } else if (v !== null) {
        if (type === "n") {
          const n = Number(v);
          if (style.isDate) {
            value = formatSerial(n, style.numFmt, date1904);
          } else {
            value = formatNumber(n, !/[.eE]/.test(v), style.numFmt);
            num = true;
          }
        } else if (type === "s") {
          value = strings[Number(v)] ?? "";
          isString = true;
        } else if (type === "b") {
          value = Number(v) ? "TRUE" : "FALSE";
        } else if (type === "d") {
          const t = new Date(v);
          value = Number.isNaN(t.getTime()) ? v : t.getUTCHours() || t.getUTCMinutes()
            ? `${t.toISOString().slice(0, 10)} ${t.toISOString().slice(11, 16)}` : t.toISOString().slice(0, 10);
        } else {
          value = v; // "str" (a formula's text result) and "e" (an error such as #DIV/0!)
          isString = true;
        }
      }
      const cell: Cell = { value, num, style };
      const f = child(c, "f");
      if (f && f.attrs.t !== "array" && f.attrs.t !== "dataTable") {
        let formula = "=" + f.text;
        if (f.attrs.t === "shared") {
          const master = shared.get(f.attrs.si ?? "");
          if (master) formula = translateFormula(master.formula, master.at, [r, colNo]);
          else if (formula !== "=") shared.set(f.attrs.si ?? "", { formula, at: [r, colNo] });
        }
        cell.formula = formula;
      } else if (!f && isString && value !== null && value.startsWith("=")) {
        cell.formula = value; // as the old server did: text starting with "=" reads as a formula
      }
      cells.set(`${r},${colNo}`, cell);
    }
  }
  return cells;
}

function sheetData(name: string, root: XmlNode, strings: string[], styles: Style[], date1904: boolean): Sheet | null {
  const cells = readCells(root, strings, styles, date1904);
  const filled = [...cells].filter(([, c]) => c.value !== null || c.formula !== undefined).map(([k]) => k);
  if (!filled.length) return null;
  const filledSet = new Set(filled);
  const merges: [number, number, number, number][] = [];
  for (const m of children(child(root, "mergeCells"), "mergeCell")) {
    const [a, b = a] = (m.attrs.ref ?? "").split(":");
    const p = parseRef(a), q = parseRef(b);
    if (p && q) merges.push([Math.min(p[0], q[0]), Math.min(p[1], q[1]), Math.max(p[0], q[0]), Math.max(p[1], q[1])]);
  }
  let maxRow = 0, maxCol = 0;
  for (const k of filled) {
    const [r, c] = k.split(",").map(Number);
    maxRow = Math.max(maxRow, r);
    maxCol = Math.max(maxCol, c);
  }
  for (const [r1, c1, r2, c2] of merges) {
    if (filledSet.has(`${r1},${c1}`)) {
      maxRow = Math.max(maxRow, r2);
      maxCol = Math.max(maxCol, c2);
    }
  }
  const truncated = maxRow > MAX_ROWS || maxCol > MAX_COLS;
  maxRow = Math.min(maxRow, MAX_ROWS);
  maxCol = Math.min(maxCol, MAX_COLS);

  const spans = new Map<string, [number, number]>();
  const hidden = new Set<string>();
  for (const [r1, c1, r2full, c2full] of merges) {
    if (r1 > maxRow || c1 > maxCol) continue;
    const r2 = Math.min(r2full, maxRow), c2 = Math.min(c2full, maxCol);
    spans.set(`${r1},${c1}`, [r2 - r1 + 1, c2 - c1 + 1]);
    for (let r = r1; r <= r2; r++) for (let c = c1; c <= c2; c++) if (r !== r1 || c !== c1) hidden.add(`${r},${c}`);
  }

  const format = child(root, "sheetFormatPr");
  const defaultWidth = Number(format?.attrs.defaultColWidth) || 8.43;
  const colWidth: (number | null)[] = Array(maxCol + 1).fill(null);
  for (const col of children(child(root, "cols"), "col")) {
    const lo = Number(col.attrs.min), hi = Math.min(Number(col.attrs.max) || lo, maxCol);
    // Like openpyxl: no width attribute means 13 characters, a zero width the sheet default.
    const width = flag(col, "hidden") ? 0 : col.attrs.width === undefined ? 13 : Number(col.attrs.width) || defaultWidth;
    for (let c = lo; c <= hi; c++) colWidth[c] = width;
  }
  const widths: number[] = [];
  for (let c = 1; c <= maxCol; c++) {
    const w = colWidth[c];
    widths.push(w === 0 ? 0 : roundHalfEven((w ?? defaultWidth) * 7 + 5));
  }

  const rows: (SheetCell | null)[][] = [];
  for (let r = 1; r <= maxRow; r++) {
    const row: (SheetCell | null)[] = [];
    for (let c = 1; c <= maxCol; c++) {
      const key = `${r},${c}`;
      if (hidden.has(key)) {
        row.push(null);
        continue;
      }
      const out: SheetCell = {};
      const cell = cells.get(key);
      if (cell && filledSet.has(key)) {
        if (cell.formula !== undefined) out.f = cell.formula;
        out.v = cell.value ?? cell.formula ?? "";
        if (cell.num) out.num = true;
      }
      const s = cell?.style;
      if (s?.styled) {
        if (s.b) out.b = true;
        if (s.i) out.i = true;
        if (s.u) out.u = true;
        if (s.color) out.color = s.color;
        if (s.bg) out.bg = s.bg;
        if (s.align) out.align = s.align;
        if (s.wrap) out.wrap = true;
      }
      const span = spans.get(key);
      if (span) [out.rs, out.cs] = span;
      row.push(out);
    }
    rows.push(row);
  }
  while (rows.length && rows[rows.length - 1].every((cell) => !cell || (!cell.v && !cell.bg))) rows.pop();
  return { name, widths, rows, truncated };
}

function resolve(target: string): string {
  if (target.startsWith("/")) return target.slice(1);
  const parts = ("xl/" + target).split("/");
  const out: string[] = [];
  for (const p of parts) {
    if (p === "..") out.pop();
    else if (p !== ".") out.push(p);
  }
  return out.join("/");
}

export async function workbookPreview(zip: Zip): Promise<{ kind: "sheets"; sheets: Sheet[]; active: number }> {
  const workbookXml = await zip.text("xl/workbook.xml");
  if (!workbookXml) throw new Error("no workbook part");
  const workbook = parseXml(workbookXml);
  const rels = new Map<string, { target: string; type: string }>();
  const relsXml = await zip.text("xl/_rels/workbook.xml.rels");
  for (const rel of relsXml ? children(parseXml(relsXml), "Relationship") : []) {
    rels.set(rel.attrs.Id, { target: rel.attrs.Target ?? "", type: rel.attrs.Type ?? "" });
  }
  const strings = readSharedStrings(await zip.text("xl/sharedStrings.xml"));
  const styles = readStyles(await zip.text("xl/styles.xml"));
  const date1904 = flag(child(workbook, "workbookPr"), "date1904");
  const all = children(child(workbook, "sheets"), "sheet");
  const activeTab = Number(child(child(workbook, "bookViews"), "workbookView")?.attrs.activeTab ?? 0);
  const activeName = all[activeTab]?.attrs.name;

  const sheets: Sheet[] = [];
  for (const s of all) {
    const rel = rels.get(s.attrs.id ?? "");
    if (!rel || !rel.type.endsWith("/worksheet")) continue; // chartsheets, dialog sheets
    if ((s.attrs.state ?? "visible") !== "visible") continue;
    const xml = await zip.text(resolve(rel.target));
    if (xml === null) continue;
    const sheet = sheetData(s.attrs.name ?? "", parseXml(xml), strings, styles, date1904);
    if (sheet) sheets.push(sheet);
  }
  const active = sheets.findIndex((s) => s.name === activeName);
  return { kind: "sheets", sheets, active: active < 0 ? 0 : active };
}
