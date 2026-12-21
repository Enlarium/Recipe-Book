"""Import rules from ``importer.rules`` (default ``import_rules.toml``): folder meanings, ingredient aliases,
and the knobs triage uses.

Folder rules match any folder name in a file's path, ignoring case::

    [folders."Desserts"]
    category = "Dessert"        # add a Recipe category tag
    [folders."Reitired"]
    archived = true             # import, then archive
    [folders."Info"]
    skip = true                 # not recipes
    [folders."Hungarian Cookbook"]
    route = "manual"            # register the files, extract by hand

    [ingredient_aliases]
    "mayo" = "Mayonnaise"       # spelling as written = canonical name
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FolderRule:
    category: str | None = None
    archived: bool = False
    skip: bool = False
    route: str | None = None
    tags: list[tuple[str, str]] = field(default_factory=list)  # (category, name)


@dataclass
class Rules:
    folders: dict[str, FolderRule] = field(default_factory=dict)
    ingredient_aliases: dict[str, str] = field(default_factory=dict)
    #: Glob patterns of file names to ignore entirely (editor lock files etc.).
    ignore: list[str] = field(
        default_factory=lambda: [".~lock.*", "~$*", ".DS_Store", "Thumbs.db", "desktop.ini", "._*"]
    )
    #: PDFs with more pages than this go to the agent tier.
    max_pdf_pages: int = 6
    #: Spreadsheet segments with more structured versions than this go to the agent tier.
    max_versions: int = 3

    def folder_rule(self, folders: list[str]) -> FolderRule:
        """Merge the rules of every folder in the path (outermost first)."""
        merged = FolderRule()
        lower = {k.lower(): v for k, v in self.folders.items()}
        for name in folders:
            rule = lower.get(name.lower())
            if rule is None:
                continue
            merged.category = rule.category or merged.category
            merged.archived = merged.archived or rule.archived
            merged.skip = merged.skip or rule.skip
            merged.route = rule.route or merged.route
            merged.tags += rule.tags
        return merged


def load_rules(path: Path | str | None = None) -> Rules:
    if path is None:
        from recipes import config

        path = config.get().importer.rules
    path = Path(path)
    if not path.exists():
        return Rules()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    rules = Rules()
    for name, spec in data.get("folders", {}).items():
        rules.folders[name] = FolderRule(
            category=spec.get("category"),
            archived=bool(spec.get("archived", False)),
            skip=bool(spec.get("skip", False)),
            route=spec.get("route"),
            tags=[(t["category"], t["name"]) for t in spec.get("tags", [])],
        )
    rules.ingredient_aliases = dict(data.get("ingredient_aliases", {}))
    if "ignore" in data:
        rules.ignore = list(data["ignore"])
    triage = data.get("triage", {})
    rules.max_pdf_pages = int(triage.get("max_pdf_pages", rules.max_pdf_pages))
    rules.max_versions = int(triage.get("max_versions", rules.max_versions))
    return rules
