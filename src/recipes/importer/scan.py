"""Scan a directory or zip archive into the manifest, and compute file features.

Files are identified by SHA-256, so re-scanning the same inputs, or a new
batch that overlaps an old one, only adds files that have never been seen.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .rules import Rules
from .workspace import ManifestEntry, Workspace

SUPPORTED = {"xlsx", "xlsm", "docx", "pdf", "jpg", "jpeg", "png", "webp", "gif"}
IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "gif"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ext(path: Path) -> str:
    name = path.name.lower()
    return name.rsplit(".", 1)[-1] if "." in name else ""


def _safe_extract(zip_path: Path, dest: Path) -> None:
    """Extract an archive without letting member names escape ``dest``."""
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir() or info.filename.startswith("__MACOSX/"):
                continue
            # Unix symlinks are stored with mode bits in external_attr.
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            target = (root / info.filename).resolve()
            if not target.is_relative_to(root):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                with z.open(info) as src, open(target, "wb") as out:
                    while chunk := src.read(1 << 20):
                        out.write(chunk)


@dataclass
class ScanResult:
    added: list[ManifestEntry] = field(default_factory=list)
    known: int = 0
    in_database: int = 0
    duplicates: int = 0
    ignored: int = 0


def scan(
    source: Path,
    ws: Workspace,
    rules: Rules,
    *,
    batch: str | None = None,
    db_checksums: set[str] | None = None,
) -> ScanResult:
    source = source.resolve()
    if source.is_file() and zipfile.is_zipfile(source):
        batch = batch or re.sub(r"[^A-Za-z0-9._-]+", "_", source.stem)
        root = ws.inbox / batch
        _safe_extract(source, root)
    elif source.is_dir():
        batch = batch or re.sub(r"[^A-Za-z0-9._-]+", "_", source.name)
        root = source
    elif source.is_file():
        batch = batch or "files"
        root = source.parent
    else:
        raise FileNotFoundError(source)

    files = [source] if source.is_file() and not zipfile.is_zipfile(source) else sorted(
        p for p in root.rglob("*") if p.is_file()
    )
    result = ScanResult()
    seen_now: dict[str, ManifestEntry] = {}
    for path in files:
        if any(fnmatch.fnmatch(path.name, pat) for pat in rules.ignore) or path.suffix.lower() == ".zip":
            result.ignored += 1
            continue
        if ws.root in path.resolve().parents and not str(path.resolve()).startswith(str(ws.inbox)):
            result.ignored += 1  # never scan our own drafts/caches
            continue
        digest = sha256_file(path)
        rel = str(path.relative_to(root))
        if digest in seen_now:
            seen_now[digest].log(f"identical copy at {batch}:{rel}")
            result.duplicates += 1
            continue
        if digest in ws.entries:
            ws.entries[digest].log(f"seen again at {batch}:{rel}")
            result.known += 1
            continue
        if db_checksums and digest in db_checksums:
            result.in_database += 1
            continue
        entry = ManifestEntry(
            sha256=digest,
            batch=batch,
            path=str(path.resolve()),
            source_path=rel,
            ext=_ext(path),
            size=path.stat().st_size,
        )
        entry.log(f"scanned from {source}")
        ws.entries[digest] = entry
        seen_now[digest] = entry
        result.added.append(entry)
    ws.save()
    return result


# --- Features -------------------------------------------------------------------


def compute_features(path: Path, ext: str) -> dict[str, Any]:
    """Cheap structural facts that triage uses to pick a route."""
    try:
        if ext in ("xlsx", "xlsm"):
            from .extract.xlsx import analyze_workbook

            return {"kind": "spreadsheet", **analyze_workbook(path).features()}
        if ext == "docx":
            from .extract.docx import read_lines

            return {"kind": "document", **read_lines(path).features()}
        if ext == "pdf":
            return {"kind": "pdf", **_pdf_features(path)}
        if ext in IMAGE_EXTS:
            from PIL import Image

            with Image.open(path) as im:
                return {"kind": "image", "width": im.width, "height": im.height}
        if ext in ("txt", "md"):
            text = path.read_text(errors="replace")
            return {
                "kind": "text",
                "chars": len(text),
                "link_only": bool(re.fullmatch(r"\s*https?://\S+\s*", text)),
            }
        return {"kind": "unsupported"}
    except Exception as e:  # corrupt or unexpected files go to a human
        return {"kind": "error", "error": f"{type(e).__name__}: {e}"[:300]}


_PDF_KEYWORDS = re.compile(r"\b(ingredients?|directions?|instructions?|method|tbsp|tsp|cups?)\b", re.I)


def _pdf_features(path: Path) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = len(reader.pages)
    chars = []
    keywords = 0
    for page in reader.pages[:12]:
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        chars.append(len(text.strip()))
        keywords += len(_PDF_KEYWORDS.findall(text))
    return {
        "pages": pages,
        "text_chars": sum(chars),
        "text_layer": sum(chars) >= 200,
        "recipe_keywords": keywords,
    }
