import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { previewBytes, PreviewError, previewKind } from "../src/preview";
import { formatNumber, formatSerial, sixSignificant, translateFormula } from "../src/preview/xlsx";
import { parseXml } from "../src/preview/xml";
import type { DocBlock, Preview, SheetCell } from "../src/types";

declare const FIXTURES: string; // set by run.mjs
const fixture = (name: string) => new Uint8Array(readFileSync(FIXTURES + name));

async function preview(name: string): Promise<Preview> {
  const kind = previewKind(name, null);
  assert.ok(kind);
  return previewBytes(fixture(name), kind);
}

test("spreadsheet: values, styles, merges, widths", async () => {
  const p = await preview("stew.xlsx");
  assert.equal(p.kind, "sheets");
  if (p.kind !== "sheets") return;
  // The empty sheet and the hidden one are left out.
  assert.deepEqual(p.sheets.map((s) => s.name), ["Stew", "Big"]);
  assert.equal(p.active, 0);
  const [stew, big] = p.sheets;
  assert.deepEqual(stew.widths, [215, 64, 64, 64, 64, 0]); // A is 30 wide, F hidden
  assert.deepEqual(stew.rows[0][0], {
    v: "Beef stew", b: true, i: true, u: true, color: "#c00000", bg: "#ffff00", rs: 1, cs: 3,
  });
  assert.equal(stew.rows[0][1], null); // covered by the merge
  const row = (r: number) => stew.rows[r - 1].map((c) => (c as SheetCell).v ?? "");
  assert.deepEqual(row(3).slice(1), ["1.5", "lb", "=B3*2", "<b>not markup</b>", "hidden column"]);
  assert.equal((stew.rows[2][3] as SheetCell).f, "=B3*2"); // never calculated: the formula shows
  assert.deepEqual(row(4).slice(0, 5), ["1,234,567.89", "0.12", "26%", "2", "0.333333"]);
  assert.deepEqual(row(5).slice(0, 5), ["2024-03-09 14:30", "2024-03-09", "06:45:00", "TRUE", "1.2345e-05"]);
  assert.deepEqual(stew.rows[5][0], { v: "Wrapped and centred", align: "center", wrap: true });
  assert.equal(stew.rows.length, 9);
  assert.equal(stew.truncated, false);
  // Past 1000 rows or 60 columns a sheet is cut off.
  assert.equal(big.truncated, true);
  assert.equal(big.rows.length, 1000);
  assert.equal(big.widths.length, 60);
});

test("spreadsheet: shared formulas are moved to each cell", async () => {
  const p = await preview("shared.xlsx");
  if (p.kind !== "sheets") return assert.fail(p.kind);
  const cells = p.sheets[0].rows.map((r) => r[1] as SheetCell);
  assert.deepEqual(cells.map((c) => [c.f, c.v]), [["=A1+1", "11"], ["=A2+1", "21"], ["=A3+1", "=A3+1"]]);
});

test("document: headings, lists, runs, tables", async () => {
  const p = await preview("stew.docx");
  if (p.kind !== "document") return assert.fail(p.kind);
  const text = (b: DocBlock) => (b.type === "table" ? "" : b.runs.map((r) => r.t).join(""));
  assert.deepEqual(p.blocks.map((b) => [b.type, text(b)]), [
    ["title", "Stew"], ["h1", "Ingredients"], ["ul", "Beef"], ["ul", "Onions"], ["ol", "Brown it"],
    ["p", "Brown it. Then <i>simmer</i>."], ["p", ""], ["p", "Serves 4"], ["table", ""],
  ]); // the trailing blank paragraphs are dropped
  const para = p.blocks[5];
  assert.ok(para.type === "p");
  assert.deepEqual(para.runs, [{ t: "Brown it.", b: true }, { t: " Then <i>simmer</i>.", i: true }]);
  assert.equal((p.blocks[7] as { align?: string }).align, "center");
  const table = p.blocks[8];
  assert.ok(table.type === "table");
  const cellText = table.rows.map((r) => r.map((c) => c.map(text).join("|")));
  // A horizontal merge is one cell; a vertical one repeats its content, as python-docx did.
  assert.deepEqual(cellText, [["Item", "Amount"], ["Beef", "1", ""], ["Beef", "2", ""]]);
});

test("text files", async () => {
  const p = await preview("notes.txt");
  assert.deepEqual(p, { kind: "text", text: "Café notes\r\n<script>x</script>\n", truncated: false });
});

test("bad and oversized files are refused with a message", async () => {
  await assert.rejects(preview("broken.xlsx"), (e: unknown) =>
    e instanceof PreviewError && /damaged/.test(e.message));
  await assert.rejects(preview("bomb.xlsx"), (e: unknown) =>
    e instanceof PreviewError && /too large/.test(e.message));
  await assert.rejects(previewBytes(fixture("stew.docx"), "sheets"), (e: unknown) =>
    e instanceof PreviewError && /Could not read this spreadsheet/.test(e.message));
  assert.equal(previewKind("photo.jpg", "image/jpeg"), null);
  assert.equal(previewKind(null, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"), "sheets");
});

test("number formats follow the old server", () => {
  assert.equal(formatNumber(0.125, false, "0.00"), "0.12");
  assert.equal(formatNumber(0.375, false, "0.00"), "0.38");
  assert.equal(formatNumber(-1234.5, false, "#,##0"), "-1,234");
  assert.equal(formatNumber(2.5, false, "0"), "2");
  assert.equal(formatNumber(3.5, false, "0"), "4");
  assert.equal(formatNumber(42, true, "General"), "42");
  assert.equal(formatNumber(0.5, false, "0.0%"), "50.0%");
  assert.equal(sixSignificant(123456789), "1.23457e+08");
  assert.equal(sixSignificant(0.0001), "0.0001");
  assert.equal(sixSignificant(-2.5e-7), "-2.5e-07");
  assert.equal(formatSerial(45360.5, "yyyy-mm-dd h:mm", false), "2024-03-09 12:00");
  assert.equal(formatSerial(1.5, "[h]:mm:ss", false), "1 day, 12:00:00");
  assert.equal(formatSerial(0, "yyyy-mm-dd", true), "00:00:00");
  assert.equal(formatSerial(1, "yyyy-mm-dd", true), "1904-01-02");
});

test("shared formula translation", () => {
  assert.equal(translateFormula("=A1+$B$1+B$2+$C3", [1, 1], [3, 2]), "=B3+$B$1+C$2+$C5");
  assert.equal(translateFormula('=SUM(A1:A3)&"A1"&LOG10(A1)', [1, 2], [2, 2]), '=SUM(A2:A4)&"A1"&LOG10(A2)');
  assert.equal(translateFormula("='My Sheet'!A1+Sheet2!B1", [1, 1], [2, 1]), "='My Sheet'!A2+Sheet2!B2");
  assert.equal(translateFormula("=SUM(A:A)+SUM(1:1)", [1, 1], [2, 2]), "=SUM(B:B)+SUM(2:2)");
});

test("the XML reader", () => {
  const root = parseXml(`<?xml version="1.0"?><!-- c --><w:doc a="1 &amp; 2"><w:t>x &lt;y&gt; &#233;<![CDATA[<z>]]></w:t><e/></w:doc>`);
  assert.equal(root.name, "doc");
  assert.equal(root.attrs.a, "1 & 2");
  assert.equal(root.children[0].text, "x <y> é<z>");
  assert.throws(() => parseXml(`<!DOCTYPE x [<!ENTITY a "b">]><x/>`));
  assert.throws(() => parseXml(`<a><b></a>`));
});
