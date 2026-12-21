"""Group files that hold the same recipe.

Files are grouped by a normalized form of their name, so ``Peach Cobbler.pdf``
(the original) and ``Peach Cobbler.xlsx`` (the cook's version), or
``Xander/Chili.docx`` and ``Chili.xlsx``, become one recipe with several
sources. Every multi-file group is flagged for review. Photos whose names
differ only by a page marker ("Macaroons 1", "Macaroons 2") are grouped and
read together.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from .scan import IMAGE_EXTS
from .workspace import ManifestEntry

_STOP = {"and", "with", "the", "a", "an", "of", "in", "recipe", "easy", "best", "new", "my"}
_PAGE = re.compile(r"\s+(?:(?:p\.?|page|pg\.?|part)\s*)?(?:\d{1,2}|i{1,3}|iv)$", re.I)


def title_key(file_name: str, *, strip_page: bool = False) -> str:
    s = file_name
    s = re.sub(r"\.(xlsb|xlsx|xls|docx?|pdf|jpe?g|png|webp|gif|txt)$", "", s, flags=re.I)
    s = re.sub(r"\.(xlsb|xlsx)$", "", s, flags=re.I)  # "Zuppa Toscana.xlsb.xlsx"
    s = re.split(r"\s+[-_|]\s+", s)[0]  # "Lemon Pie - Sally's Baking Addiction"
    s = s.replace("_", "'").replace("&", " and ")
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"\b\d{1,2}-\d{1,2}-\d{2,4}\b", " ", s)  # dates
    s = re.sub(r"--.*$", " ", s)  # "Pork Roast--Oven"
    s = s.lower()
    if strip_page:
        s = _PAGE.sub("", s.strip())
    s = re.sub(r"[^a-z0-9' ]+", " ", s)
    words = [w for w in s.split() if w not in _STOP]
    return " ".join(words)


def slug(key: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")
    return s[:80] or "untitled"


def assign_groups(
    entries: list[ManifestEntry], *, fuzzy: float = 92, locked: set[str] | None = None
) -> dict[str, list[ManifestEntry]]:
    """Set ``entry.group`` for every entry and return the groups.

    Skipped and manual files each get their own group. Others are grouped by
    title key; keys within ``fuzzy`` similarity are merged ("Caserole" vs
    "Casserole").
    """
    locked = locked or set()
    groups: dict[str, list[ManifestEntry]] = {}
    keys: dict[str, str] = {}  # key -> group id
    # Files in groups that were already approved or loaded keep their group;
    # a new file never joins one of those (it gets its own, flagged as similar).
    for e in entries:
        if e.group in locked:
            groups.setdefault(e.group, []).append(e)
            keys.setdefault(title_key(e.name, strip_page=e.ext in IMAGE_EXTS), e.group)
    for e in sorted(entries, key=lambda e: e.source_path):
        if e.group in locked:
            continue
        if e.route in ("skip", "manual") or e.status == "duplicate":
            gid = f"{slug(title_key(e.name))}-{e.sha256[:8]}"
        else:
            key = title_key(e.name, strip_page=e.ext in IMAGE_EXTS)
            gid = keys.get(key)
            if gid is None:
                for other, other_gid in keys.items():
                    if fuzz.ratio(key, other) >= fuzzy:
                        gid = other_gid
                        break
            if gid is None:
                gid = base = slug(key)
                n = 2
                while gid in groups:  # a different key with the same slug
                    gid = f"{base}-{n}"
                    n += 1
            if gid in locked:
                note = f"similar to already imported group '{gid}'"
                if note not in e.reasons:
                    e.reasons.append(note)
                gid = base = f"{gid}-new"
                n = 2
                while gid in groups and gid in locked:
                    gid = f"{base}{n}"
                    n += 1
            else:
                keys[key] = gid
        e.group = gid
        groups.setdefault(gid, []).append(e)
    return groups
