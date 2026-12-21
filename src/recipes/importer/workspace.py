"""On-disk state of an import: the manifest, extracted files, drafts and caches.

Layout under ``importer.workspace_dir`` (default ``import/`` next to the config file)::

    manifest.jsonl        one ManifestEntry per file, keyed by sha256
    inbox/<batch>/        files unpacked from zip archives
    extractions/<sha>.json  FileExtraction per file (or per page set)
    drafts/<group>.json   GroupDraft: the unit of review and loading
    cache/                Claude responses, keyed by input hash + prompt version
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from pydantic import BaseModel, Field

from .draft import FileExtraction, GroupDraft

Route = Literal["xlsx", "docx", "llm", "agent", "manual", "skip"]
FileStatus = Literal["new", "triaged", "extracted", "failed", "duplicate", "skipped", "manual"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ManifestEntry(BaseModel):
    sha256: str
    batch: str
    path: str  # where the file is now (absolute)
    source_path: str  # path relative to what was scanned, e.g. "Desserts/Pie.pdf"
    ext: str
    size: int
    status: FileStatus = "new"
    duplicate_of: str | None = None
    features: dict[str, Any] = Field(default_factory=dict)
    route: Route | None = None
    confidence: float | None = None
    reasons: list[str] = Field(default_factory=list)
    group: str | None = None
    #: Key of the FileExtraction this file's content is in (shared by page sets).
    extraction: str | None = None
    folder_category: str | None = None
    archived: bool = False
    error: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)  # input/output tokens spent
    history: list[str] = Field(default_factory=list)

    @property
    def id(self) -> str:
        return self.sha256[:12]

    @property
    def folders(self) -> list[str]:
        return list(Path(self.source_path).parts[:-1])

    @property
    def name(self) -> str:
        return Path(self.source_path).name

    def log(self, message: str) -> None:
        self.history.append(f"{now()} {message}")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


class Workspace:
    def __init__(self, root: Path | str | None = None):
        if root is None:
            from recipes import config

            root = config.get().importer.workspace_dir
        self.root = Path(root).resolve()
        self.manifest_path = self.root / "manifest.jsonl"
        self.inbox = self.root / "inbox"
        self.extractions = self.root / "extractions"
        self.drafts = self.root / "drafts"
        self.cache = self.root / "cache"
        self._entries: dict[str, ManifestEntry] | None = None

    # --- manifest --------------------------------------------------------------

    @property
    def entries(self) -> dict[str, ManifestEntry]:
        if self._entries is None:
            self._entries = {}
            if self.manifest_path.exists():
                for line in self.manifest_path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        e = ManifestEntry.model_validate_json(line)
                        self._entries[e.sha256] = e
        return self._entries

    def save(self) -> None:
        text = "".join(e.model_dump_json() + "\n" for e in self.entries.values())
        _atomic_write(self.manifest_path, text)

    def find(self, ref: str) -> ManifestEntry:
        """Look an entry up by sha256 prefix or source path."""
        matches = [e for e in self.entries.values() if e.sha256.startswith(ref) or e.source_path == ref]
        if len(matches) != 1:
            raise KeyError(f"{ref!r} matches {len(matches)} files")
        return matches[0]

    # --- extractions -------------------------------------------------------------

    def extraction_path(self, key: str) -> Path:
        return self.extractions / f"{key}.json"

    def save_extraction(self, key: str, ex: FileExtraction) -> None:
        _atomic_write(self.extraction_path(key), ex.model_dump_json(indent=2))

    def load_extraction(self, key: str) -> FileExtraction | None:
        p = self.extraction_path(key)
        return FileExtraction.model_validate_json(p.read_text()) if p.exists() else None

    # --- drafts ------------------------------------------------------------------

    def draft_path(self, group: str) -> Path:
        return self.drafts / f"{group}.json"

    def save_draft(self, draft: GroupDraft) -> None:
        _atomic_write(self.draft_path(draft.group), draft.model_dump_json(indent=2))

    def load_draft(self, group: str) -> GroupDraft:
        return GroupDraft.model_validate_json(self.draft_path(group).read_text())

    def iter_drafts(self) -> Iterator[GroupDraft]:
        if self.drafts.exists():
            for p in sorted(self.drafts.glob("*.json")):
                yield GroupDraft.model_validate_json(p.read_text())

    # --- cache -------------------------------------------------------------------

    def cache_get(self, key: str) -> dict | None:
        p = self.cache / f"{key}.json"
        return json.loads(p.read_text()) if p.exists() else None

    def cache_put(self, key: str, value: dict) -> None:
        _atomic_write(self.cache / f"{key}.json", json.dumps(value, indent=2, default=str))
