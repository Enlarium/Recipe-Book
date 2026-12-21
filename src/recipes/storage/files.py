"""Object storage for original documents and attachments.

A local directory stands in for object storage until one is chosen:
``put`` copies a file to ``$ASSET_DIR/originals/<sha256><ext>`` and returns
that object key. Swap this module for S3/R2 later; callers only see keys.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import shutil
from dataclasses import dataclass
from pathlib import Path


def asset_dir() -> Path:
    return Path(os.environ.get("ASSET_DIR", "assets")).resolve()


@dataclass
class StoredObject:
    key: str
    sha256: str
    size: int
    content_type: str | None


def put(path: Path, *, sha256: str | None = None) -> StoredObject:
    path = Path(path)
    if sha256 is None:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        sha256 = h.hexdigest()
    ext = path.suffix.lower()
    key = f"originals/{sha256}{ext}"
    target = asset_dir() / key
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".part")
        shutil.copyfile(path, tmp)
        os.replace(tmp, target)
    content_type = mimetypes.guess_type(path.name)[0]
    return StoredObject(key, sha256, path.stat().st_size, content_type)


def open_object(key: str):
    return open(asset_dir() / key, "rb")
