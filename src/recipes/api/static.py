"""The built web interface (``static/build/``), served cheaply.

``frontend/build.mjs`` puts a content hash in every file name except
``index.html`` and writes ``.br`` and ``.gz`` copies next to each text file.
So:

- a hashed file never changes: browsers may keep it for a year without asking;
- ``index.html`` is checked on every load (``no-cache``), so a new build shows
  up at once;
- a browser that accepts Brotli or gzip gets the precompressed copy, and the
  server never compresses anything at request time.
"""

from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path

from starlette.datastructures import Headers
from starlette.responses import FileResponse, Response
from starlette.staticfiles import NotModifiedResponse, StaticFiles
from starlette.types import Scope

#: esbuild's [hash]: eight characters of A-Z and 0-9 after a dash.
HASHED = re.compile(r"-[A-Z0-9]{8}\.")
IMMUTABLE = "public, max-age=31536000, immutable"
#: Content-Encoding, file suffix, in order of preference.
ENCODINGS = (("br", ".br"), ("gzip", ".gz"))


def _accepted(header: str) -> set[str]:
    out = set()
    for part in header.split(","):
        name, _, params = part.strip().partition(";")
        q = params.strip()
        if q.startswith("q=") and q[2:].strip() in ("0", "0.0", "0.00", "0.000"):
            continue
        if name:
            out.add(name.strip().lower())
    return out


class BuiltFiles(StaticFiles):
    def __init__(self, directory: Path) -> None:
        super().__init__(directory=directory, html=True, check_dir=False)
        # The build doesn't change while the server runs: find the compressed copies once.
        self._compressed: dict[str, os.stat_result] = {}
        if directory.is_dir():
            for path in directory.rglob("*"):
                if path.suffix in (".br", ".gz") and path.is_file():
                    self._compressed[os.path.realpath(path)] = path.stat()

    def file_response(self, full_path, stat_result: os.stat_result, scope: Scope, status_code: int = 200) -> Response:
        request_headers = Headers(scope=scope)
        name = os.path.basename(full_path)
        headers = {"Cache-Control": IMMUTABLE if HASHED.search(name) else "no-cache"}
        accepted = _accepted(request_headers.get("accept-encoding", ""))
        path, stat = full_path, stat_result
        media_type = None
        real = os.path.realpath(full_path)
        for encoding, suffix in ENCODINGS:
            compressed = self._compressed.get(f"{real}{suffix}")
            if compressed is not None:
                headers["Vary"] = "Accept-Encoding"
                if encoding in accepted:
                    path, stat = f"{real}{suffix}", compressed
                    headers["Content-Encoding"] = encoding
                    break
        if path is not full_path:  # the type of what it decompresses to
            media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        response = FileResponse(path, status_code=status_code, stat_result=stat, headers=headers, media_type=media_type)
        if self.is_not_modified(response.headers, request_headers):
            return NotModifiedResponse(response.headers)
        return response
