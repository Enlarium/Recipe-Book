"""Writes the Office files the preview tests read: uv run python frontend/test/make_fixtures.py

The files are committed; rerun this only to change them.
"""

import datetime as dt
import zipfile
from pathlib import Path

import docx
import openpyxl
from docx.enum.text import WD_ALIGN_PARAGRAPH
from openpyxl.styles import Alignment, Font, PatternFill

OUT = Path(__file__).parent / "fixtures"


def workbook() -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stew"
    ws["A1"] = "Beef stew"
    ws["A1"].font = Font(bold=True, italic=True, underline="single", color="FFC00000")
    ws["A1"].fill = PatternFill("solid", fgColor="FFFFFF00")
    ws.merge_cells("A1:C1")
    ws["B3"], ws["C3"], ws["D3"] = 1.5, "lb", "=B3*2"  # never calculated: the formula shows
    ws["E3"] = "<b>not markup</b>"
    ws["A4"] = 1234567.891
    ws["A4"].number_format = "#,##0.00"
    ws["B4"] = 0.125
    ws["B4"].number_format = "0.00"  # an exact tie: rounds to even, 0.12
    ws["C4"] = 0.256
    ws["C4"].number_format = "0%"
    ws["D4"] = 2.5
    ws["D4"].number_format = "0"
    ws["E4"] = 1 / 3
    ws["A5"] = dt.datetime(2024, 3, 9, 14, 30)
    ws["B5"] = dt.date(2024, 3, 9)
    ws["C5"] = dt.time(6, 45)
    ws["D5"] = True
    ws["E5"] = 0.000012345
    ws["A6"] = "Wrapped and centred"
    ws["A6"].alignment = Alignment(horizontal="center", wrap_text=True)
    for r in range(7, 10):
        ws.cell(r, 1, r)
        ws.cell(r, 2, f"=A{r}*$A$7+SUM(A$7:A{r})")
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["F"].hidden = True
    ws["F3"] = "hidden column"
    wb.create_sheet("Empty")
    hidden = wb.create_sheet("Secret")
    hidden["A1"] = "not shown"
    hidden.sheet_state = "hidden"
    big = wb.create_sheet("Big")
    for r in range(1, 1006):
        big.cell(r, 1, r)
    big.cell(1, 70, "far right")
    wb.active = 0
    wb.save(OUT / "stew.xlsx")


def shared_formulas() -> None:
    # openpyxl never writes shared formulas; Excel does. Patch one in by hand.
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in range(1, 4):
        ws.cell(r, 1, r * 10)
    ws["B1"] = "=A1+1"
    ws["B2"] = "=A2+1"
    ws["B3"] = "=A3+1"
    path = OUT / "shared.xlsx"
    wb.save(path)
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    xml = parts["xl/worksheets/sheet1.xml"].decode()
    for old, new in [
        ("<f>A1+1</f><v></v>", '<f t="shared" ref="B1:B3" si="0">A1+1</f><v>11</v>'),
        ("<f>A2+1</f><v></v>", '<f t="shared" si="0"/><v>21</v>'),
        ("<f>A3+1</f><v></v>", '<f t="shared" si="0"/>'),  # never calculated
    ]:
        assert old in xml, old
        xml = xml.replace(old, new)
    parts["xl/worksheets/sheet1.xml"] = xml.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in parts.items():
            z.writestr(n, data)


def document() -> None:
    d = docx.Document()
    d.add_heading("Stew", level=0)
    d.add_heading("Ingredients", level=1)
    d.add_paragraph("Beef", style="List Bullet")
    d.add_paragraph("Onions", style="List Bullet")
    d.add_paragraph("Brown it", style="List Number")
    p = d.add_paragraph()
    p.add_run("Brown ").bold = True
    p.add_run("it.").bold = True
    p.add_run(" Then <i>simmer</i>.").italic = True
    d.add_paragraph()
    centred = d.add_paragraph("Serves 4")
    centred.alignment = WD_ALIGN_PARAGRAPH.CENTER
    t = d.add_table(rows=3, cols=3)
    t.cell(0, 0).text = "Item"
    t.cell(0, 1).merge(t.cell(0, 2)).text = "Amount"
    t.cell(1, 0).merge(t.cell(2, 0)).text = "Beef"
    t.cell(1, 1).text = "1"
    t.cell(2, 1).text = "2"
    d.add_paragraph()
    d.add_paragraph()
    d.save(OUT / "stew.docx")


def bomb() -> None:
    # 100 MB of zeros in one entry: a few hundred KB on disk.
    with zipfile.ZipFile(OUT / "bomb.xlsx", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
        with z.open("xl/sharedStrings.xml", "w") as f:
            chunk = b"0" * (1 << 20)
            for _ in range(100):
                f.write(chunk)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    workbook()
    shared_formulas()
    document()
    bomb()
    (OUT / "notes.txt").write_bytes("Café notes\r\n<script>x</script>\n".encode())
    (OUT / "broken.xlsx").write_bytes(b"PK\x03\x04 not really a zip")
