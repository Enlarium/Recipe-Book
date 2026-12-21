"""Word document recipes: a title, optional metadata, ingredient lines, then steps.

Handles list-formatted and plain-paragraph ingredients, quantities split into
their own paragraph (``"1½"`` then ``"lb. lamb shoulder"``), line breaks inside
a paragraph, "Step N" markers, and ``Prep Time:``/``Servings:`` metadata.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import docx

from ..draft import ConfigurationDraft, FileExtraction, OptionDraft, PositionDraft, RecipeDraft
from ..normalize import clean_text, parse_ingredient_line, parse_quantity

_ING_HEADER = re.compile(r"^ingredients?\s*:?$", re.I)
_INSTR_HEADER = re.compile(
    r"^(instructions?|directions?|preparation|method|steps|procedure|how to make it)\s*:?$", re.I
)
_STEP_ONLY = re.compile(r"^step\s*\d+\s*:?$", re.I)
_STEP_PREFIX = re.compile(r"^(?:step\s*\d+\s*[:.)-]?\s*|\d{1,2}\s*[.)]\s+)", re.I)
_NOTE_PREFIX = re.compile(r"^(tips?|notes?|do ahead|make ahead|variations?)\b\s*:?\s*", re.I)
_TIME = re.compile(r"^(prep(?:aration)?|cook(?:ing)?|total|rest(?:ing)?|inactive)\s*time\s*:?\s*(.+)$", re.I)
_SERVINGS = re.compile(r"^(?:servings|serves|yield|makes)\s*:?\s*(.+)$", re.I)
_URL = re.compile(r"https?://\S+")


def parse_duration(text: str) -> int | None:
    """"1 hr 20 mins" -> 4800 seconds. Ranges keep the low end."""
    total = 0
    found = False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(h(?:ou)?rs?|hr|h|min(?:ute)?s?|m)\b", text, re.I):
        found = True
        total += float(num) * (3600 if unit.lower().startswith("h") else 60)
    return int(total) if found else None


@dataclass
class DocLine:
    text: str
    is_list: bool = False


@dataclass
class DocSummary:
    lines: list[DocLine]
    images: int
    ingredient_like: int = 0
    long_lines: int = 0
    title: str | None = None

    def features(self) -> dict:
        return {
            "paragraphs": len(self.lines),
            "images": self.images,
            "ingredient_like_lines": self.ingredient_like,
            "long_lines": self.long_lines,
            "list_lines": sum(1 for l in self.lines if l.is_list),
            "title": self.title,
        }


def read_lines(path: Path) -> DocSummary:
    document = docx.Document(str(path))
    lines: list[DocLine] = []
    for p in document.paragraphs:
        is_list = p._p.pPr is not None and p._p.pPr.numPr is not None
        for part in p.text.split("\n"):
            t = clean_text(_URL.sub("", part))
            if t:
                lines.append(DocLine(t, is_list))
    for table in document.tables:
        for row in table.rows:
            cells = [clean_text(c.text) for c in row.cells]
            t = " ".join(dict.fromkeys(c for c in cells if c))
            if t:
                lines.append(DocLine(t, True))
    # "1½" on its own line, the rest on the next.
    merged: list[DocLine] = []
    for line in lines:
        if merged and re.fullmatch(r"[\d\s/.½¼¾⅓⅔⅛-]+", merged[-1].text) and not re.fullmatch(
            r"[\d\s/.½¼¾⅓⅔⅛-]+", line.text
        ):
            merged[-1] = DocLine(f"{merged[-1].text} {line.text}", merged[-1].is_list or line.is_list)
        else:
            merged.append(line)
    with zipfile.ZipFile(path) as z:
        images = sum(1 for n in z.namelist() if n.startswith("word/media/"))
    summary = DocSummary(merged, images)
    summary.ingredient_like = sum(1 for l in merged if _ingredient_like(l))
    summary.long_lines = sum(1 for l in merged if len(l.text) > 80)
    first = merged[0].text if merged else None
    if first and not _ingredient_like(merged[0]) and len(first) <= 80:
        summary.title = first
    return summary


def _ingredient_like(line: DocLine) -> bool:
    t = line.text
    if len(t) > 110 or (t.endswith(".") and len(t) > 50):
        return False
    q = parse_quantity(t)
    return q.value is not None and bool(q.rest) and not _STEP_PREFIX.match(t)


@dataclass
class _State:
    mode: str = "pre"  # pre | ingredients | instructions
    ingredients: list[tuple[str | None, str]] = field(default_factory=list)  # (section, line)
    instructions: list[str] = field(default_factory=list)
    description: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    section: str | None = None


def extract_docx(path: Path, sha256: str, summary: DocSummary | None = None) -> FileExtraction:
    summary = summary or read_lines(path)
    lines = summary.lines
    title = summary.title or path.stem
    start = 1 if summary.title else 0
    st = _State()
    times: dict[str, int] = {}
    servings = None
    servings_text = None

    for line in lines[start:]:
        t = line.text
        if m := _TIME.match(t):
            secs = parse_duration(m.group(2))
            kind = m.group(1).lower()
            if secs is not None:
                if kind.startswith("prep"):
                    times["preparation_time_seconds"] = secs
                elif kind.startswith("cook"):
                    times["cooking_time_seconds"] = secs
                elif kind.startswith(("rest", "inactive")):
                    times["resting_time_seconds"] = secs
            continue
        if (m := _SERVINGS.match(t)) and len(t) < 60:
            q = parse_quantity(m.group(1))
            servings, servings_text = q.value, m.group(1)
            continue
        if _ING_HEADER.match(t):
            st.mode = "ingredients"
            continue
        if _INSTR_HEADER.match(t):
            st.mode = "instructions"
            continue
        if _STEP_ONLY.match(t):
            st.mode = "instructions"
            continue
        if m := _NOTE_PREFIX.match(t):
            if st.mode == "instructions" or len(t) > 40:
                st.notes.append(t)
                continue
        if st.mode in ("pre", "ingredients"):
            if _ingredient_like(line) or (
                st.mode == "ingredients" and len(t) <= 70 and not t.endswith(".") and not t.endswith(":")
            ):
                st.mode = "ingredients"
                st.ingredients.append((st.section, t))
                continue
            if t.endswith(":") and len(t) <= 50:
                st.section = t.rstrip(":").strip()
                continue
            if st.mode == "pre":
                # A short unquantified line in the opening ("Kosher salt") is an
                # ingredient when ingredients are already flowing nearby.
                if len(t) <= 40 and not t.endswith(".") and st.ingredients:
                    st.ingredients.append((st.section, t))
                else:
                    st.description.append(t)
                continue
            # A long line after the ingredients: the steps have started.
            st.mode = "instructions"
        step = _STEP_PREFIX.sub("", t).strip()
        if step:
            st.instructions.append(step)

    positions = []
    for section, text in st.ingredients:
        p = parse_ingredient_line(text)
        if not p.name:
            continue
        options = [
            OptionDraft(
                ingredient=p.name,
                quantity=p.quantity,
                unit=p.unit,
                preparation=p.preparation,
                notes=p.note_text,
            )
        ]
        options += [OptionDraft(ingredient=a) for a in p.alternatives]
        positions.append(PositionDraft(options=options, notes=section, raw=p.raw))

    problems = []
    if summary.images and len(positions) < 3:
        problems.append(f"document has {summary.images} image(s) and little text; content may be in the images")
    recipe = RecipeDraft(
        name=title,
        description=" ".join(st.description) or None,
        notes="\n".join(st.notes) or None,
        configurations=[
            ConfigurationDraft(
                name="Original",
                description=servings_text if servings_text and servings is None else None,
                servings=servings,
                is_default=True,
                positions=positions,
                origin="document",
            )
        ],
        instructions=st.instructions,
        sources=[sha256],
        **times,
    )
    return FileExtraction(
        sha256s=[sha256],
        tier="deterministic",
        is_recipe=bool(positions),
        recipes=[recipe] if positions else [],
        problems=problems,
    )


def render_docx_text(path: Path) -> str:
    """Plain text of a document, for the Claude tiers."""
    return "\n".join(("- " if l.is_list else "") + l.text for l in read_lines(path).lines)


def docx_images(path: Path) -> list[tuple[str, bytes]]:
    """Embedded pictures (name, bytes), for documents that hold scanned pages."""
    with zipfile.ZipFile(path) as z:
        return [
            (n, z.read(n))
            for n in sorted(z.namelist())
            if n.startswith("word/media/") and n.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"))
        ]
