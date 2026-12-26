"""Ingredient options from parsed text, shared by the spreadsheet and Word parsers."""

from __future__ import annotations

from ..draft import OptionDraft, PositionDraft
from ..normalize import ParsedLine, parse_ingredient_line


def alternative(text: str) -> OptionDraft:
    """A substitution, which may have its own amount: "2 teaspoons dried oregano"."""
    p = parse_ingredient_line(text)
    if p.quantity is None or not p.name:
        return OptionDraft(ingredient=text)
    return OptionDraft(
        ingredient=p.name, quantity=p.quantity, unit=p.unit, preparation=p.preparation, notes=p.note_text
    )


def line_position(p: ParsedLine, section: str | None) -> PositionDraft:
    first = OptionDraft(
        ingredient=p.name, quantity=p.quantity, unit=p.unit, preparation=p.preparation, notes=p.note_text
    )
    return PositionDraft(options=[first, *map(alternative, p.alternatives)], notes=section, raw=p.raw)
