"""Object storage for original documents and attachments.

A local directory stands in for object storage until one is chosen:
``put`` copies a file to ``<storage.asset_dir>/originals/<sha256><ext>`` and returns
that object key. Swap this module for S3/R2 later; callers only see keys.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from recipes import config


def asset_dir() -> Path:
    return config.get().storage.asset_dir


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


# --- Uploads ----------------------------------------------------------------------------

#: Types ``mimetypes`` may not know (it reads the system's tables, which a small server lacks).
_CONTENT_TYPES = {
    ".avif": "image/avif",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".webp": "image/webp",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

#: Images every current browser shows, so they can be a recipe's display image.
DISPLAY_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp", "image/avif"}


def content_type_of(filename: str) -> str | None:
    return _CONTENT_TYPES.get(Path(filename).suffix.lower()) or mimetypes.guess_type(filename)[0]


class Upload:
    """A file being received: written to a temporary file and hashed as it comes,
    so it is never whole in memory. ``store`` gives it its name; ``discard``
    (always call it) removes the temporary file if it wasn't stored."""

    def __init__(self) -> None:
        folder = asset_dir() / "originals"
        folder.mkdir(parents=True, exist_ok=True)
        self._path = folder / f".upload-{uuid.uuid4().hex}.part"
        self._file = open(self._path, "xb")
        self._hash = hashlib.sha256()
        self.size = 0

    def write(self, chunk: bytes) -> None:
        self._file.write(chunk)
        self._hash.update(chunk)
        self.size += len(chunk)

    @property
    def sha256(self) -> str:
        return self._hash.hexdigest()

    def store(self, filename: str, *, key: str | None = None) -> StoredObject:
        """Keep the file, under its checksum or as the existing object ``key``."""
        self._file.close()
        ext = Path(filename).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
            ext = ""
        key = key or f"originals/{self.sha256}{ext}"
        target = asset_dir() / key
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(self._path, target)
        return StoredObject(key, self.sha256, self.size, content_type_of(filename))

    def discard(self) -> None:
        self._file.close()
        self._path.unlink(missing_ok=True)


def delete_object(key: str) -> None:
    """Delete a stored file. Missing is fine; a key outside the store is left alone."""
    root = asset_dir().resolve()
    path = (root / key).resolve()
    if path.is_relative_to(root) and path.is_file():
        path.unlink()


# --- Thumbnails -------------------------------------------------------------------------
#
# Search results show each recipe's photo at about 100 px. Sending the original
# (often several MB from a phone) costs the server disk reads and bandwidth on
# every page, so a small WebP copy is made once: by the importer when it stores a
# photo, or by the browser that uploads one. The server never decodes an image.
# A photo without a thumbnail falls back to the original.

#: Longest edge of a thumbnail, in pixels (about 3x the size it is shown at).
THUMBNAIL_EDGE = 320
THUMBNAIL_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp", "image/tiff"}


def thumbnail_key(sha256: str) -> str:
    return f"thumbnails/{sha256}.webp"


def thumbnail_path(sha256: str | None) -> Path | None:
    """The thumbnail for the file with this checksum, if one has been made."""
    if not sha256:
        return None
    path = asset_dir() / thumbnail_key(sha256)
    return path if path.is_file() else None


def save_thumbnail(sha256: str, webp: bytes) -> None:
    """Keep a thumbnail made elsewhere (the browser that uploaded the photo)."""
    target = asset_dir() / thumbnail_key(sha256)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".webp.part")
    tmp.write_bytes(webp)
    os.replace(tmp, target)


def make_thumbnail(key: str, sha256: str, *, force: bool = False) -> bool:
    """Write the thumbnail of stored image ``key``; False if it isn't an image Pillow can read."""
    target = asset_dir() / thumbnail_key(sha256)
    if target.exists() and not force:
        return True
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(asset_dir() / key) as im:
            im.draft("RGB", (THUMBNAIL_EDGE, THUMBNAIL_EDGE))  # JPEG: decode at a reduced size
            im = ImageOps.exif_transpose(im)
            im.thumbnail((THUMBNAIL_EDGE, THUMBNAIL_EDGE))
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".webp.part")
            im.save(tmp, "WEBP", quality=75, method=4)
            os.replace(tmp, target)
    except (UnidentifiedImageError, OSError, ValueError):
        return False
    return True
