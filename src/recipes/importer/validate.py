"""Checks that decide whether a draft is loadable, needs a look, or must escalate.

``structural`` runs on one file's extraction and only checks shape: it is
what decides whether a Claude escalation is worth trying. ``group`` runs on
the assembled draft and adds findings a reviewer should see.
"""

from __future__ import annotations

import re

from .draft import FileExtraction, Issue, RecipeDraft
from .normalize import CANONICAL_UNITS, is_commentary, is_fragment, parse_quantity

MAX_NAME_LEN = 60


def suspicious_name(name: str) -> str | None:
    """Why an ingredient name looks misread, or None. These load fine but are wrong."""
    if is_commentary(name):
        return "reads like a remark"
    if is_fragment(name):
        return "has no noun"
    if parse_quantity(name).value is not None or re.match(r"(?:and|or|plus|each|per|about)\b", name, re.I):
        return "starts like an amount"
    if name.count("(") != name.count(")") or re.search(r"--|\$", name):
        return "has leftover punctuation"
    return None


def structural(ex: FileExtraction) -> list[Issue]:
    issues: list[Issue] = []
    for p in ex.problems:
        if p.startswith("review:"):
            issues.append(Issue(level="review", message=p.removeprefix("review:").strip()))
        elif p.startswith("info:"):
            issues.append(Issue(level="info", message=p.removeprefix("info:").strip()))
        else:
            issues.append(Issue(level="info", message=p))
    if not ex.is_recipe:
        return issues
    if not ex.recipes:
        issues.append(Issue(level="error", message="no recipe found"))
    for r in ex.recipes:
        issues += recipe_issues(r)
    if ex.tier != "deterministic" and ex.confidence < 0.7:
        issues.append(Issue(level="review", message=f"Claude's confidence is {ex.confidence:.2f}"))
    return issues


def recipe_issues(r: RecipeDraft) -> list[Issue]:
    out: list[Issue] = []

    def add(level, message):
        out.append(Issue(level=level, message=message, recipe=r.name))

    if not r.name.strip():
        add("error", "recipe has no name")
    if not r.configurations:
        add("error", "recipe has no ingredient list")
        return out
    defaults = [c for c in r.configurations if c.is_default]
    if len(defaults) != 1:
        add("error", f"{len(defaults)} default configurations (need exactly 1)")
    names = [c.name for c in r.configurations]
    if len(set(names)) != len(names):
        add("error", f"duplicate configuration names: {names}")
    for c in r.configurations:
        if len(c.positions) < 2 and not (len(r.configurations) > 1 and not c.is_default):
            add("error", f"configuration '{c.name}' has {len(c.positions)} ingredient(s)")
        if c.servings is not None and c.servings <= 0:
            add("error", f"configuration '{c.name}' has servings {c.servings}")
        for pos in c.positions:
            if not pos.options:
                add("error", f"empty ingredient line in '{c.name}'")
            for o in pos.options:
                if not o.ingredient.strip():
                    add("error", f"blank ingredient name in '{c.name}' (line {pos.raw!r})")
                elif len(o.ingredient) > MAX_NAME_LEN:
                    add("error", f"ingredient name looks unparsed: {o.ingredient[:80]!r}")
                elif why := suspicious_name(o.ingredient):
                    add("review", f"check the ingredient {o.ingredient!r} in '{c.name}': it {why} (line {pos.raw!r})")
                if o.quantity is not None and o.quantity < 0:
                    add("error", f"negative quantity for {o.ingredient!r}")
                if o.unit is not None and o.unit not in CANONICAL_UNITS:
                    add("info", f"unknown unit {o.unit!r} for {o.ingredient!r}; kept in notes")
        missing = sum(1 for p in c.positions if p.options and p.options[0].quantity is None)
        if c.is_default and c.positions and missing / len(c.positions) > 0.5:
            add("review", f"most ingredients in '{c.name}' have no quantity")
    if not r.instructions:
        add("info", "no instructions")
    return out


def has_errors(issues: list[Issue]) -> bool:
    return any(i.level == "error" for i in issues)
