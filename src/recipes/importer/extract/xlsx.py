"""Spreadsheet recipes.

The collection's spreadsheets share a loose layout:

* ``A1`` is the title. Column A below it often holds the original recipe as
  free text: ingredient lines, then instructions.
* One or more *structured blocks* hold the cook's own version, one ingredient
  per row: ``quantity | unit | ingredient | calories/unit | total`` (e.g.
  C:G or K:O). A ``SUM`` row closes the block, with the number of servings
  (and a label like "large ladles") just to its right.
* Blocks side by side are alternative versions; **the rightmost block is the
  default configuration**. Blocks stacked vertically are further versions,
  unless column A starts a new ingredient list beside them, which means a
  second recipe in the same sheet.

``analyze_workbook`` finds this structure (triage uses it to decide whether a
file is safe to parse deterministically) and ``extract_xlsx`` turns it into
drafts. Calorie columns are ignored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter
from rapidfuzz import fuzz

from ..draft import ConfigurationDraft, FileExtraction, OptionDraft, PositionDraft, RecipeDraft
from ..normalize import (
    canonical_unit,
    clean_text,
    ingredient_key,
    is_commentary,
    looks_like_unit,
    parse_ingredient_line,
    parse_number_cell,
    parse_quantity,
    size_word,
    split_inline_substitution,
    split_leading_preparation,
    split_package,
    tidy_ingredient_text,
)
from .options import alternative, line_position

_HEADER = re.compile(
    r"^(ingredients?|instructions?|directions?|method|preparation|steps?|notes?|procedure)\s*:?$",
    re.I,
)
#: "Relish:", "For the sauce", "Dijon Cream Sauce (makes 1 cup):"
_SECTION = re.compile(r"^(?:(?:for|to make) (?:the )?[^\W\d_][^\W\d_]*(?: [^\W\d_]+){0,6}:?|[^\W\d_][\w ,&'()-]{1,45}:)$", re.I)
_NUMBERED = re.compile(r"^(?:step\s*)?\d{1,2}\s*[.):]\s*|^step\s*\d{1,2}\s*", re.I)
_SOURCE = re.compile(r"^(read more at|source|from|adapted from)\b|https?://", re.I)
#: A title with a remark in the same cell: "Meatloaf Be sure to grease the foil!"
_MIN_REMARK_WORDS = 3
#: Text pasted from a web page is often cut into cells of about this many characters.
_WRAP_WIDTH = 70
_NOT_NOTE = re.compile(r"calorie|per serving|^servings?|^total|:$", re.I)
_LABELS = {"total", "totals", "servings", "servings:", "per serving", "calories/serving:",
           "calories", "cal", "per cup"}


@dataclass
class Line:
    row: int
    kind: str  # title | ingredient | instruction | header | source | section | note
    text: str


@dataclass
class Item:
    row: int
    quantity: Decimal | None
    unit_text: str | None
    name: str
    note: str | None = None


@dataclass
class Block:
    sheet: str
    col: int  # quantity column; unit = col+1, name = col+2, total = col+4
    top: int
    bottom: int
    items: list[Item] = field(default_factory=list)
    sum_row: int | None = None
    servings: Decimal | None = None
    servings_label: str | None = None
    header: str | None = None
    #: The number by the totals is an amount ("16 | oz", "4 | cups"), not servings.
    yield_amount: str | None = None

    @property
    def ref(self) -> str:
        return f"{self.sheet}!{get_column_letter(self.col)}{self.top}:{get_column_letter(self.col + 4)}{self.sum_row or self.bottom}"


@dataclass
class Segment:
    """One recipe inside a sheet."""

    start: int
    title: str | None
    lines: list[Line] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    plan: "BlockPlan | None" = None

    @property
    def ingredient_lines(self) -> list[Line]:
        return [l for l in self.lines if l.kind == "ingredient"]

    @property
    def instruction_lines(self) -> list[Line]:
        return [l for l in self.lines if l.kind == "instruction"]


@dataclass
class SheetLayout:
    name: str
    title: str | None
    segments: list[Segment]
    blocks: list[Block]
    cells: dict[tuple[int, int], object]
    formulas: set[tuple[int, int]]
    consumed: set[tuple[int, int]] = field(default_factory=set)
    side_notes: dict[tuple[int, int], str] = field(default_factory=dict)


@dataclass
class WorkbookLayout:
    sheets: list[SheetLayout]

    def features(self) -> dict:
        blocks = [b for s in self.sheets for b in s.blocks]
        segs = [g for s in self.sheets for g in s.segments]
        return {
            "sheets": len(self.sheets),
            "sheet_names": [s.name for s in self.sheets],
            "title": self.sheets[0].title if self.sheets else None,
            "blocks": len(blocks),
            "block_refs": [b.ref for b in blocks],
            "segments": len(segs),
            "max_blocks_per_segment": max((len(g.blocks) for g in segs), default=0),
            "colA_ingredient_lines": sum(len(g.ingredient_lines) for g in segs),
            "instruction_lines": sum(len(g.instruction_lines) for g in segs),
            "block_items": sum(len(b.items) for b in blocks),
            "stacked_default_tie": any(_stacked_tie(g.blocks, g.plan) for g in segs),
            "components": sum(len(c) for g in segs if g.plan for c in g.plan.components.values()),
            "ambiguous_components": sum(len(g.plan.ambiguous) for g in segs if g.plan),
            "versions_per_segment": max((len(g.plan.versions) for g in segs if g.plan), default=0),
            "unassigned_blocks": sum(len(s.blocks) for s in self.sheets) - sum(len(g.blocks) for g in segs),
        }


# --- Analysis -----------------------------------------------------------------


def _text(v) -> str | None:
    if v is None or isinstance(v, (int, float)):
        return None
    s = clean_text(str(v))
    return s or None


def _is_number(v) -> bool:
    return parse_number_cell(v) is not None


def _load(path: Path):
    values = openpyxl.load_workbook(path, data_only=True)
    formulas = openpyxl.load_workbook(path, data_only=False)
    return values, formulas


def _sheet_cells(ws_values, ws_formulas):
    cells: dict[tuple[int, int], object] = {}
    formulas: set[tuple[int, int]] = set()
    for row in ws_values.iter_rows():
        for c in row:
            v = c.value
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            cells[(c.row, c.column)] = v
    for row in ws_formulas.iter_rows():
        for c in row:
            if isinstance(c.value, str) and c.value.startswith("="):
                formulas.add((c.row, c.column))
                # A formula whose cached value is missing still marks the cell.
                cells.setdefault((c.row, c.column), None)
    return cells, formulas


def _formula_text(ws_formulas, r, c) -> str:
    v = ws_formulas.cell(r, c).value
    return v if isinstance(v, str) else ""


def _find_blocks(name: str, cells, formulas, ws_formulas) -> list[Block]:
    def is_name(r, c):
        t = _text(cells.get((r, c)))
        return bool(t) and not _is_number(t) and len(t) <= 70 and t.lower() not in _LABELS

    triples: dict[int, list[int]] = {}
    for (r, c), v in cells.items():
        if not _is_number(v):
            continue
        if looks_like_unit(_text(cells.get((r, c + 1)))) and is_name(r, c + 2):
            triples.setdefault(c, []).append(r)

    blocks: list[Block] = []
    for c, rows in triples.items():
        rows.sort()
        runs: list[list[int]] = [[rows[0]]]
        for r in rows[1:]:
            if r - runs[-1][-1] <= 3:
                runs[-1].append(r)
            else:
                runs.append([r])
        for run in runs:
            if len(run) < 2:
                continue
            b = Block(sheet=name, col=c, top=run[0], bottom=run[-1])
            # Trailing name-only rows ("pitas") up to the SUM row.
            r = b.bottom + 1
            while r <= b.bottom + 4:
                if any("SUM(" in _formula_text(ws_formulas, r, cc).upper() for cc in range(c, c + 7)):
                    b.sum_row = r
                    break
                if is_name(r, c + 2):
                    b.bottom = r
                r += 1
            if b.sum_row is None:
                for rr in range(b.bottom, b.bottom + 3):
                    if any("SUM(" in _formula_text(ws_formulas, rr, cc).upper() for cc in range(c, c + 7)):
                        b.sum_row = rr
                        break
            for rr in range(b.top, b.bottom + 1):
                if not is_name(rr, c + 2):
                    continue
                b.items.append(
                    Item(
                        row=rr,
                        quantity=parse_number_cell(cells.get((rr, c))),
                        unit_text=_text(cells.get((rr, c + 1))),
                        name=_text(cells.get((rr, c + 2))) or "",
                    )
                )
            blocks.append(b)
    blocks.sort(key=lambda b: (b.top, b.col))
    return blocks


def _occupied(blocks: list[Block], r: int, c: int) -> bool:
    for b in blocks:
        end = b.sum_row or b.bottom
        if b.top - 1 <= r <= end + 2 and b.col <= c <= b.col + 4:
            return True
    return False


def _servings_and_notes(sheet: SheetLayout) -> None:
    cells, formulas, blocks = sheet.cells, sheet.formulas, sheet.blocks
    for b in blocks:
        for r, c in [(r, c) for r in range(b.top, b.bottom + 1) for c in range(b.col, b.col + 5)]:
            if (r, c) in cells:
                sheet.consumed.add((r, c))
        last = b.sum_row or b.bottom
        for r in range(last, last + 1) if b.sum_row else ():
            for c in range(b.col, b.col + 5):
                sheet.consumed.add((r, c))
        # Servings: a plain number just right of the totals, near the end.
        found = False
        for r in range(b.bottom, last + 3):
            for c in range(b.col + 5, b.col + 9):
                v = cells.get((r, c))
                if (r, c) in formulas or v is None or _occupied([x for x in blocks if x is not b], r, c):
                    continue
                n = parse_number_cell(v)
                if n is not None and 0 < n <= 200:
                    b.servings = n
                    sheet.consumed.add((r, c))
                    labels = []
                    for cc in (c - 1, c + 1, c + 2):
                        t = _text(cells.get((r, cc)))
                        if t and (r, cc) not in formulas:
                            sheet.consumed.add((r, cc))
                            if t.lower().rstrip(":") not in ("servings", "serving"):
                                labels.append(t)
                    b.servings_label = " ".join(labels) or None
                    first = (labels[0].split() or [""])[0] if labels else ""
                    if labels and canonical_unit(first) and "serving" not in labels[0].lower():
                        b.yield_amount = f"{n:f} {labels[0]}"
                        b.servings = None
                        b.servings_label = None
                    found = True
                    break
            if found:
                break
        # A label above the block ("2 x 3L dishes").
        for r in (b.top - 1, b.top - 2):
            texts = [
                _text(cells.get((r, c)))
                for c in range(b.col, b.col + 5)
                if (r, c) not in formulas and _text(cells.get((r, c)))
            ]
            if texts and r >= 2:
                b.header = " ".join(texts)
                for c in range(b.col, b.col + 5):
                    sheet.consumed.add((r, c))
                break
        # Notes to the right of an ingredient row ("or 4 T Dijon and 2 tsp honey").
        for item in b.items:
            for c in range(b.col + 5, b.col + 8):
                t = _text(cells.get((item.row, c)))
                if t and (item.row, c) not in sheet.consumed and not _occupied(
                    [x for x in blocks if x is not b], item.row, c
                ):
                    item.note = f"{item.note}; {t}" if item.note else t
                    sheet.consumed.add((item.row, c))


def _continues(prev: Line, above: str, text: str) -> bool:
    """Whether ``text`` is the rest of ``prev``, a step that was cut at a line width.
    ``above`` is the cell right above: the last piece of ``prev``."""
    if prev.kind not in ("instruction", "note") or _NUMBERED.match(text) or _SECTION.match(text):
        return False
    if not above or re.search(r"[.!?:][\"')”’]*$", above):
        return False
    if parse_quantity(text).value is not None:  # likely an ingredient, unless mid-list
        return above.endswith((",", ";"))
    return text[0].islower() or len(above) >= _WRAP_WIDTH


def _classify_column_a(cells, formulas, blocks, title_row: int | None) -> list[Line]:
    if any(b.col == 1 for b in blocks):
        return []
    lines: list[Line] = []
    seen_instruction = False
    in_notes = False
    last_row, above = 0, ""
    for (r, c), v in sorted(cells.items()):
        if c != 1 or (r, c) in formulas or r == title_row:
            continue
        t = _text(v)
        if not t:
            continue
        if r != last_row + 1:
            above = ""
        joined = bool(lines) and _continues(lines[-1], above, t)
        last_row, above = r, t
        if joined:
            lines[-1].text += f" {t}"
            continue
        if _HEADER.match(t):
            lines.append(Line(r, "header", t))
            in_notes = t.lower().startswith("note") and seen_instruction
            if t.lower().startswith(("instruction", "direction", "method", "prep", "step", "procedure")):
                seen_instruction = True
            continue
        if _SOURCE.search(t):
            lines.append(Line(r, "source", t))
            continue
        if in_notes:
            lines.append(Line(r, "note", t))
            continue
        if _SECTION.match(t):
            lines.append(Line(r, "section", t.rstrip(":").strip()))
            continue
        if _NUMBERED.match(t) and not parse_quantity(t).rest.lower().startswith(
            ("cup", "tsp", "tbsp", "oz", "lb", "c ", "t ")
        ):
            lines.append(Line(r, "instruction", t))
            seen_instruction = True
            continue
        q = parse_quantity(t.lstrip("(-–• "))
        sentence = t.endswith(".") and len(t) > 40
        if q.value is not None and len(re.sub(r"\([^()]*\)", "", t)) < 110 and not sentence:
            lines.append(Line(r, "ingredient", t))
        elif len(t) <= 60 and not t.endswith(".") and not seen_instruction:
            lines.append(Line(r, "ingredient", t))
        elif len(t) <= 40 and not t.endswith("."):
            # A short heading among the instructions ("Baking", "Dredging method").
            lines.append(Line(r, "section", t.rstrip(":").strip()))
        else:
            lines.append(Line(r, "instruction", t))
            seen_instruction = True
    return lines


def _segments(lines: list[Line], title: str | None) -> list[Segment]:
    """Split column A into recipes: an ingredient list that follows a run of
    instructions starts a new recipe."""
    segs = [Segment(start=1, title=title)]
    instr_run = 0  # instruction lines since the last ingredient
    for i, line in enumerate(lines):
        if line.kind == "instruction":
            instr_run += 1
        elif line.kind == "ingredient":
            if instr_run >= 2 and segs[-1].ingredient_lines:
                nxt = [l for l in lines[i + 1 : i + 4] if l.kind != "section"][:2]
                if len(nxt) == 2 and all(n.kind == "ingredient" for n in nxt):
                    # A section line right before is the new recipe's title.
                    prev = segs[-1].lines[-1] if segs[-1].lines else None
                    new_title = None
                    if prev is not None and prev.kind == "section":
                        segs[-1].lines.pop()
                        new_title = prev.text
                    segs.append(Segment(start=line.row, title=new_title))
            instr_run = 0
        segs[-1].lines.append(line)
    return segs


def _sheet_title(ws_name: str, cells, multi: bool, stem: str = "") -> tuple[str | None, tuple[int, int] | None, str | None]:
    """The sheet's title, its cell, and a remark that was written after it."""
    def in_table(r, c):
        """The unit or the name in "2 | T | oil": no title, though it is in the first row."""
        return any(
            _is_number(cells.get((r, n))) and looks_like_unit(_text(cells.get((r, n + 1)))) and n < c <= n + 2
            for n in (c - 1, c - 2)
        )

    first = sorted((r, c) for (r, c), v in cells.items() if _text(v))
    title, cell, remark = None, None, None
    for r, c in first[:3]:
        t = _text(cells[(r, c)])
        if r <= 2 and t and parse_quantity(t).value is None and len(t) <= 80 and not (
            looks_like_unit(t) or in_table(r, c)
        ):
            title, cell = t, (r, c)
            break
    if title and stem and title.lower().startswith(stem.lower() + " "):
        rest = title[len(stem):].strip()
        if rest[:1].isupper() and rest.endswith(("!", ".")) and len(rest.split()) >= _MIN_REMARK_WORDS:
            title, remark = title[: len(stem)], rest
    generic = re.fullmatch(r"sheet\s*\d+", ws_name.strip(), re.I)
    if multi and not generic:
        if not title:
            title = f"{stem} ({ws_name})" if stem and ws_name.lower() not in stem.lower() else ws_name
        elif ws_name.lower() not in title.lower() and title.lower() not in ws_name.lower():
            title = f"{title} ({ws_name})"
        elif len(ws_name) > len(title):
            title = ws_name
    return title, cell, remark


def analyze_workbook(path: Path) -> WorkbookLayout:
    values, formulas_wb = _load(path)
    raw = []
    for ws in values.worksheets:
        cells, formulas = _sheet_cells(ws, formulas_wb[ws.title])
        if any(v is not None for v in cells.values()):
            raw.append((ws, cells, formulas))
    sheets = []
    multi = len(raw) > 1
    for ws, cells, formulas in raw:
        wsf = formulas_wb[ws.title]
        title, title_cell, remark = _sheet_title(ws.title, cells, multi, path.stem)
        # A title in another column leaves column A of that row alone.
        title_row = title_cell[0] if title_cell and title_cell[1] == 1 else None
        blocks = _find_blocks(ws.title, cells, formulas, wsf)
        lines = _classify_column_a(cells, formulas, blocks, title_row)
        segs = _segments(lines, title)
        for b in blocks:
            target = segs[0]
            for s in segs:
                if s.start <= b.top + 2:
                    target = s
            target.blocks.append(b)
        sheet = SheetLayout(ws.title, title, segs, blocks, cells, formulas)
        if remark:
            segs[0].lines.append(Line(title_cell[0], "note", remark))
        if title_cell:
            sheet.consumed.add(title_cell)
        for s in segs:
            for l in s.lines:
                sheet.consumed.add((l.row, 1))
        # Continuation lines were joined to the line above.
        if not any(b.col == 1 for b in blocks):
            sheet.consumed.update((r, 1) for r, c in cells if c == 1)
        _servings_and_notes(sheet)
        for s in segs:
            s.plan = plan_blocks(s.blocks, s.lines)
        sheets.append(sheet)
    return WorkbookLayout(sheets)


# --- Versions vs. components ----------------------------------------------------


#: Ignored when comparing blocks: almost every recipe uses them.
_STAPLES = {
    "salt", "pepper", "black pepper", "kosher salt", "butter", "oil", "olive oil",
    "vegetable oil", "water", "garlic", "flour", "sugar", "milk", "egg", "onion",
    "cooking spray", "pepper flake", "red pepper flake",
}


def _keys(b: Block) -> set[str]:
    keys = {
        ingredient_key(split_leading_preparation(split_inline_substitution(i.name)[0])[0])
        for i in b.items
        if i.quantity is None or i.quantity != 0
    }
    return keys - _STAPLES


def _overlap(a: Block, b: Block) -> float:
    ka, kb = _keys(a), _keys(b)
    if not ka or not kb:
        return 0.0
    return len(ka & kb) / min(len(ka), len(kb))


@dataclass
class BlockPlan:
    """How a segment's blocks become configurations.

    ``versions``: blocks that each become a configuration. ``components`` maps a
    version block to the blocks merged into it (e.g. a relish or a side dish
    stacked below the main block). ``default``: the version that is the default.
    """

    versions: list[Block] = field(default_factory=list)
    components: dict[int, list[Block]] = field(default_factory=dict)  # id(version) -> blocks
    labels: dict[int, str] = field(default_factory=dict)  # id(component) -> label
    default: Block | None = None
    ambiguous: list[str] = field(default_factory=list)


def _section_label(lines: list[Line], top: int) -> str | None:
    """A column-A section line just above or at a block's first row ("Relish:")."""
    best = None
    for l in lines:
        if l.kind == "section" and top - 3 <= l.row <= top:
            best = l.text
    return best


def plan_blocks(blocks: list[Block], lines: list[Line] | None = None) -> BlockPlan:
    """Decide which blocks are alternative versions and which are components.

    Blocks starting on (about) the same row are side-by-side versions. A block
    stacked below another is a *version* when it shares most ingredients with
    the blocks above (e.g. Tuscan Soup made for 24 instead of 22 servings),
    and a *component* otherwise (e.g. Adobo Steak's corn relish), which is
    merged into the version above it.

    The default is the rightmost version; among stacked versions in that
    column, the lowest one.
    """
    plan = BlockPlan()
    if not blocks:
        return plan
    rows: list[list[Block]] = []
    for b in sorted(blocks, key=lambda b: (b.top, b.col)):
        if rows and abs(rows[-1][0].top - b.top) <= 2:
            rows[-1].append(b)
        else:
            rows.append([b])
    plan.versions.extend(rows[0])
    for row in rows[1:]:
        for b in row:
            best = max(plan.versions, key=lambda v: _overlap(v, b))
            if _overlap(best, b) >= 0.4:
                plan.versions.append(b)
                continue
            # A component: attach it to the version above that it lines up with.
            above = [v for v in plan.versions if v.top < b.top]
            same_col = [v for v in above if v.col == b.col]
            target = max(same_col or above, key=lambda v: v.top)
            if len(row) > 1 or len([v for v in above if v.top == target.top]) > 1:
                plan.ambiguous.append(
                    f"component {b.ref} could belong to several versions; merged into {target.ref}"
                )
            plan.components.setdefault(id(target), []).append(b)
            plan.labels[id(b)] = _section_label(lines or [], b.top) or "Component"
    right = max(v.col for v in plan.versions)
    plan.default = max((v for v in plan.versions if v.col == right), key=lambda v: v.top)
    return plan


def _stacked_tie(blocks: list[Block], plan: BlockPlan | None = None) -> bool:
    versions = plan.versions if plan else blocks
    if len(versions) < 2:
        return False
    right = max(b.col for b in versions)
    return sum(1 for b in versions if b.col == right) > 1


# --- Extraction ---------------------------------------------------------------


def _item_positions(
    b: Block, label: str | None = None, remarks: list[str] | None = None
) -> tuple[list[PositionDraft], list[str]]:
    """The block's ingredients, and what to report about them. Rows that are remarks
    ("can add nuts") are added to ``remarks`` instead."""
    infos = []
    positions = []
    for item in b.items:
        if item.quantity is None and not item.unit_text:
            if item.name.endswith(":"):  # "Added to soup:" heads the rows below it
                label = item.name.rstrip(": ")
                continue
            if is_commentary(item.name) and remarks is not None:
                remarks.append(item.name)
                continue
        if item.quantity is not None and item.quantity == 0:
            infos.append(f"{b.ref}: dropped '{item.name}' (quantity 0)")
            continue
        unit = canonical_unit(item.unit_text)
        # "1 | ea | 28-oz cans diced tomatoes": one can, not one ounce.
        size, container, text = split_package(tidy_ingredient_text(item.name))
        if not text:  # "12-oz boxes": of what?
            size, container, text = None, None, item.name
            infos.append(f"review: {b.ref}: '{item.name}' doesn't say which ingredient")
        base, alts, notes = split_inline_substitution(text)
        if size:
            notes.insert(0, size)
        if container and unit in (None, "pc"):
            unit = container
        # The name cell sometimes repeats an amount: "28 oz can tomatoes",
        # "1 teaspoon dried basil", "Cup basmati rice". Keep the table's
        # quantity and unit; move the repeated amount to the notes.
        parsed = parse_ingredient_line(base)
        if parsed.name and (parsed.quantity is not None or parsed.unit) and parsed.name != base:
            amount = base[: max(0, base.lower().find(parsed.name.lower()))].strip(" ,")
            if amount:
                notes.append(amount)
            base = parsed.name
            if parsed.preparation:
                notes.append(parsed.preparation)
            notes += [n for n in parsed.notes if n not in notes and n not in (amount or "")]
            if unit is None and parsed.unit:
                unit = parsed.unit
        # "2 ea | slices bacon": the real unit is the first word of the name.
        first, _, tail = base.partition(" ")
        if tail and unit in (None, "pc") and canonical_unit(first) not in (None, "pc"):
            unit, base = canonical_unit(first), tail
        elif parsed.name and parsed.notes:  # "butter--I use half", "ketchup to top"
            base = ", ".join(x for x in (parsed.name, parsed.preparation) if x)
            notes += [n for n in parsed.notes if n not in notes]
        base, prep = split_leading_preparation(base)
        # "tomatoes, 28 oz" / "rice, uncooked": the part after a comma is not the name.
        if "," in base:
            head, _, tail2 = base.partition(",")
            tail2 = tail2.strip()
            if head.strip() and tail2:
                base = head.strip()
                if re.search(r"\d", tail2):
                    notes.append(tail2)
                else:
                    prep = f"{prep}, {tail2}" if prep else tail2
        if item.unit_text and unit is None:
            size = size_word(item.unit_text)
            if size:
                unit = "pc"
                notes.append(size)
            else:
                notes.append(f"unit: {item.unit_text}")
                infos.append(f"{b.ref}: unknown unit '{item.unit_text}' for '{item.name}'")
        options = [
            OptionDraft(
                ingredient=base,
                quantity=item.quantity,
                unit=unit,
                preparation=prep,
                notes="; ".join(notes) or None,
            )
        ]
        options += map(alternative, alts)
        pos_notes = "; ".join(x for x in (label, item.note) if x) or None
        positions.append(PositionDraft(options=options, notes=pos_notes, raw=item.name))
    return positions, infos


def _line_configuration(lines: list[Line], sheet: str, unparsed: list[str] | None = None) -> ConfigurationDraft:
    unparsed = unparsed if unparsed is not None else []
    positions = []
    section = None
    rows = []
    for line in lines:
        if line.kind == "section":
            section = line.text
            continue
        if line.kind != "ingredient":
            continue
        p = parse_ingredient_line(line.text)
        if not p.name or len(p.name) > 60 or is_commentary(line.text):
            # Not an ingredient after all (a note or a wrapped sentence):
            # keep the text with the recipe notes instead.
            unparsed.append(line.text)
            continue
        rows.append(line.row)
        positions.append(line_position(p, section))
    origin = f"{sheet}!A{min(rows)}:A{max(rows)}" if rows else None
    return ConfigurationDraft(name="Original", positions=positions, origin=origin)


def _strip_number(text: str) -> str:
    return _NUMBERED.sub("", text, count=1).strip()


def _unrelated(title: str, stem: str) -> bool:
    """No word in common, even misspelled or joined ("Gulyasleves", "Gulyas Leves")."""
    a, b = ingredient_key(title), ingredient_key(stem)
    return fuzz.token_set_ratio(a, b) < 60 and fuzz.ratio(a.replace(" ", ""), b.replace(" ", "")) < 60


def extract_xlsx(path: Path, sha256: str, layout: WorkbookLayout | None = None) -> FileExtraction:
    layout = layout or analyze_workbook(path)
    recipes: list[RecipeDraft] = []
    problems: list[str] = []
    for sheet in layout.sheets:
        for si, seg in enumerate(sheet.segments):
            if not seg.blocks and len(seg.ingredient_lines) < 2:
                if seg.lines or si == 0:
                    problems.append(f"{sheet.name}: segment at row {seg.start} has no ingredients")
                continue
            title = seg.title or sheet.title or path.stem
            if si > 0 and not seg.title:
                title = f"{sheet.title or path.stem} ({si + 1})"
                problems.append(
                    f"review: second recipe in sheet '{sheet.name}' (row {seg.start}) has no title; named '{title}'"
                )
            elif si > 0:
                problems.append(f"review: sheet '{sheet.name}' holds more than one recipe; split off '{title}' at row {seg.start}")
            elif len(layout.sheets) == 1 and _unrelated(title, path.stem):
                problems.append(f"review: the title '{title}' doesn't match the file name '{path.stem}'")
            configs: list[ConfigurationDraft] = []
            unparsed: list[str] = []
            if len(seg.ingredient_lines) >= 2:
                original = _line_configuration(seg.lines, sheet.name, unparsed)
                if len(original.positions) >= 2:
                    configs.append(original)
            plan = seg.plan or plan_blocks(seg.blocks, seg.lines)
            problems.extend(f"review: {x}" for x in plan.ambiguous)
            used: dict[str, int] = {}
            default = None
            for i, b in enumerate(plan.versions):
                if b.servings:
                    base = f"{b.servings:f} servings"
                elif b.yield_amount:
                    base = f"Makes {b.yield_amount}"
                else:
                    base = f"Version {i + 1}"
                used[base] = used.get(base, 0) + 1
                name = base if used[base] == 1 else f"{base} ({used[base]})"
                comps = plan.components.get(id(b), [])
                main_label = None
                if comps:
                    main_label = _section_label(seg.lines, b.top)
                positions, infos = _item_positions(b, main_label, unparsed)
                origin = b.ref
                for comp in comps:
                    more, more_infos = _item_positions(comp, plan.labels.get(id(comp)), unparsed)
                    positions += more
                    infos += more_infos
                    origin += f" + {comp.ref}"
                    problems.append(f"info: merged component {comp.ref} into {b.ref}")
                problems.extend(x if x.startswith("review: ") else f"info: {x}" for x in infos)
                desc = " · ".join(x for x in (b.header, b.servings_label) if x) or None
                cfg = ConfigurationDraft(
                    name=name, description=desc, servings=b.servings, positions=positions, origin=origin
                )
                configs.append(cfg)
                if b is plan.default:
                    default = cfg
            if default is None:
                default = configs[0]
            elif _stacked_tie(seg.blocks, plan):
                problems.append(
                    f"review: '{title}' has stacked versions in its rightmost column; chose {default.origin} as default"
                )
            default.is_default = True
            notes = [_strip_number(l.text) for l in seg.lines if l.kind in ("source", "note")] + unparsed
            if si == 0:
                for (r, c), v in sorted(sheet.cells.items()):
                    t = _text(v)
                    if (
                        t
                        and (r, c) not in sheet.consumed
                        and (r, c) not in sheet.formulas
                        and len(t) > 15
                        and not _occupied(sheet.blocks, r, c)
                        and not _NOT_NOTE.search(t)
                    ):
                        notes.append(t)
            recipes.append(
                RecipeDraft(
                    name=title,
                    notes="\n".join(dict.fromkeys(notes)) or None,
                    configurations=configs,
                    instructions=[_strip_number(l.text) for l in seg.instruction_lines if _strip_number(l.text)],
                    sources=[sha256],
                )
            )
    return FileExtraction(
        sha256s=[sha256],
        tier="deterministic",
        is_recipe=bool(recipes),
        recipes=recipes,
        problems=problems,
    )


def render_workbook_text(path: Path, max_chars: int = 60_000) -> str:
    """A plain-text dump of every non-empty sheet, for the Claude tiers."""
    values, formulas_wb = _load(path)
    out = []
    for ws in values.worksheets:
        cells, formulas = _sheet_cells(ws, formulas_wb[ws.title])
        if not any(v is not None for v in cells.values()):
            continue
        out.append(f"## Sheet '{ws.title}'")
        for r in sorted({r for r, _ in cells}):
            parts = []
            for c in sorted(c for rr, c in cells if rr == r):
                v = cells[(r, c)]
                ref = f"{get_column_letter(c)}{r}"
                if (r, c) in formulas:
                    parts.append(f"{ref}={v!r} [formula {formula_text(formulas_wb[ws.title], r, c)}]")
                else:
                    parts.append(f"{ref}={v!r}")
            out.append(" | ".join(parts))
    text = "\n".join(out)
    return text[:max_chars] + ("\n[truncated]" if len(text) > max_chars else "")


def formula_text(ws, r, c) -> str:
    return _formula_text(ws, r, c)
