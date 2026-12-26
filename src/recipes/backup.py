"""Back up and restore the recipe store: every database row plus the stored files.

    recipes backup create [recipes-backup.zip] [--database-only]
    recipes backup info recipes-backup.zip [--verify]
    recipes backup restore recipes-backup.zip [--replace]
    recipes backup apply EDITED --base ORIGINAL [--write]
    recipes backup rotate

``apply`` writes hand-made edits of a database-only backup back to the database; it
is described in ``recipes.backup_apply``.

``rotate`` is the scheduled form (packaging/openrc/recipes-backup.crontab runs it
every 12 hours). It writes ``recipes-backup-<UTC time>.zip`` into ``backup.dir``, then deletes
all but the newest ``backup.keep`` such files there. Other files in that folder are
never touched.

Stored files never change: their names are their SHA-256 checksums. So ``rotate``
keeps one copy of each in ``backup.dir/files/``, shared by all its backups, and
each run copies only the files that aren't there yet. Its zips hold the rows and
the list of files they need (``"file_store": "files"`` in the manifest, format 2),
and are restored from the folder they sit in, ``files/`` included. A file no
remaining backup needs is deleted along with the last backup that needed it.
``create`` still writes everything into one zip (format 1), to move data elsewhere.

``create --database-only`` leaves the stored files out: the zip holds every row,
``recipe_asset`` included, and ``"database_only": true`` in the manifest. It is named
``recipes-db-<UTC time>.zip``, so ``rotate`` never counts or deletes it.

The archive is a plain zip file:

    manifest.json          format, schema revision, tables and columns, row counts, file checksums
    data/<table>.jsonl     one JSON object per row
    files/<object key>     every file named by recipe_asset.object_key (copied from storage.asset_dir)

It does not need pg_dump and does not depend on the PostgreSQL version. Rows are
read by reflecting the live schema, so the archive records the migration revision
it was taken at. A restore migrates the target database to that revision, loads
the rows, then upgrades to head. This means an archive taken with older code can
be restored with newer code. The whole restore runs in one transaction.
"""

from __future__ import annotations

import argparse
import base64
import enum
import fcntl
import hashlib
import re
import json
import os
import shutil
import sys
import uuid
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from recipes.storage import files

# SQLAlchemy and Alembic load inside the functions that use them: `recipes backup
# --help` then needs neither, and `create`/`rotate` never load Alembic.
if TYPE_CHECKING:
    from sqlalchemy import Connection, Engine, Table

FORMAT = "recipes-backup"
#: 1: files inside the zip. 2: files in a shared folder next to it (``file_store``).
FORMAT_VERSION = 2
#: The shared folder of ``rotate``'s backups, relative to the folder they're in.
FILE_STORE = "files"
SKIP_TABLES = {"alembic_version"}
BATCH = 1000


#: Files that are already compressed: deflating them again costs CPU (about 20x
#: as much as storing them) and saves nothing.
STORED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".avif",
                   ".zip", ".gz", ".bz2", ".xz", ".7z", ".mp4", ".mov", ".mp3", ".m4a"}
#: The names ``create`` and ``rotate`` give full backups; only these are ever deleted.
NAME = re.compile(r"recipes-backup-\d{8}-\d{6}\.zip")
#: How ``files.put`` names a stored file: its SHA-256, then its extension.
_SHA_NAME = re.compile(r"[0-9a-f]{64}(\.[^/]*)?")


class BackupError(Exception):
    pass


def default_name(now: datetime | None = None, *, database_only: bool = False) -> str:
    # Database-only backups must not match NAME: `rotate` would delete full ones to make room.
    kind = "db" if database_only else "backup"
    return f"recipes-{kind}-{(now or datetime.now(timezone.utc)):%Y%m%d-%H%M%S}.zip"


# --- values ---------------------------------------------------------------------------


def _encode(value):
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, Decimal)):
        return str(value)
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (bytes, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    raise TypeError(f"Can't store {type(value).__name__} in a backup")


def _decoder(column):
    try:
        kind = column.type.python_type
    except NotImplementedError:
        return None
    if kind in (datetime, date, time):
        return kind.fromisoformat
    if kind in (uuid.UUID, Decimal):
        return kind
    if kind is bytes:
        return base64.b64decode
    return None


def _safe_key(key: str) -> str:
    """Object keys become paths, both in the archive and on disk: keep them relative."""
    p = PurePosixPath(key)
    if not key or p.is_absolute() or ".." in p.parts or "\\" in key:
        raise BackupError(f"Unsafe object key: {key!r}")
    return p.as_posix()


def _sha256(stream) -> tuple[str, int]:
    h, size = hashlib.sha256(), 0
    for chunk in iter(lambda: stream.read(1 << 20), b""):
        h.update(chunk)
        size += len(chunk)
    return h.hexdigest(), size


def _reflect(conn: Connection) -> list[Table]:
    from sqlalchemy import MetaData

    md = MetaData()
    md.reflect(conn)
    return sorted((t for t in md.tables.values() if t.name not in SKIP_TABLES), key=lambda t: t.name)


# --- create ---------------------------------------------------------------------------


def create_backup(
    engine: Engine,
    out: Path,
    *,
    asset_root: Path | None = None,
    allow_missing_files: bool = False,
    file_store: Path | None = None,
    database_only: bool = False,
) -> dict:
    """Write a backup of the database and its files to ``out``; return the manifest.

    With ``file_store`` (a folder next to ``out``), files go there instead of into
    the zip, and only those not there yet are copied; ``manifest["files_copied"]``
    says how many were.

    With ``database_only``, only the rows are written and the asset directory is
    never read.
    """
    from sqlalchemy import select, text

    if database_only and (file_store is not None or allow_missing_files):
        raise BackupError("A database-only backup has no files: file_store and allow_missing_files don't apply")
    out = Path(out)
    part = out.with_name(out.name + ".part")
    manifest: dict = {"format": FORMAT, "format_version": 2 if file_store else 1}
    if file_store is not None:
        file_store = Path(file_store)
        if file_store.resolve().parent != out.resolve().parent:
            raise BackupError("file_store must be a folder next to the backup")
        manifest["file_store"] = file_store.name
    if database_only:
        manifest["database_only"] = True
    else:
        asset_root = Path(asset_root or files.asset_dir())
    copied = 0
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            # One snapshot for every table, so the rows are consistent with each other.
            with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn, conn.begin():
                conn.execute(text("SET TRANSACTION READ ONLY"))
                revision = _schema_revision(conn)
                if revision is None:
                    raise BackupError("The database has no schema (run `recipes migrate`)")
                manifest |= {
                    "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "schema_revision": revision,
                    "tables": {},
                }
                for table in _reflect(conn):
                    cols = [c.name for c in table.columns]
                    n = 0
                    with zf.open(f"data/{table.name}.jsonl", "w", force_zip64=True) as f:
                        order = list(table.primary_key.columns) or list(table.columns)
                        for row in conn.execute(select(table).order_by(*order)).mappings():
                            f.write(json.dumps(dict(row), default=_encode, ensure_ascii=False).encode() + b"\n")
                            n += 1
                    manifest["tables"][table.name] = {"columns": cols, "rows": n}
                keys = [] if database_only else _object_keys(conn)

            # Files are content-addressed and written before their rows, so every key
            # in the snapshot already exists unless someone removed it.
            manifest["files"], missing = {}, []
            for key in keys:
                src = asset_root / _safe_key(key)
                if not src.is_file():
                    missing.append(key)
                    continue
                if file_store is not None:
                    info, was_copied = _store_file(src, file_store, key)
                    copied += was_copied
                    manifest["files"][key] = info
                    continue
                h, size = hashlib.sha256(), 0
                info = zipfile.ZipInfo(f"files/{key}", date_time=datetime.now().timetuple()[:6])
                stored = PurePosixPath(key).suffix.lower() in STORED_SUFFIXES
                info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
                with open(src, "rb") as fin, zf.open(info, "w", force_zip64=True) as fout:
                    for chunk in iter(lambda: fin.read(1 << 20), b""):
                        h.update(chunk)
                        fout.write(chunk)
                        size += len(chunk)
                manifest["files"][key] = {"sha256": h.hexdigest(), "size": size}
            if missing:
                if not allow_missing_files:
                    raise BackupError(
                        f"{len(missing)} stored file(s) are missing from {asset_root}, e.g. {missing[0]}; "
                        "pass --allow-missing-files to back up without them"
                    )
                manifest["missing_files"] = missing
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        os.replace(part, out)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    if file_store is not None:
        manifest["files_copied"] = copied
    return manifest


def _object_keys(conn: Connection) -> list[str]:
    """The key of every stored file the database refers to."""
    from sqlalchemy import text

    return sorted(set(conn.scalars(text("SELECT object_key FROM recipe_asset"))))


def _schema_revision(conn: Connection) -> str | None:
    """What Alembic's ``get_current_revision`` returns, without loading Alembic."""
    from sqlalchemy import text

    if conn.scalar(text("SELECT to_regclass('alembic_version')")) is None:
        return None
    return conn.scalar(text("SELECT version_num FROM alembic_version"))


def _store_file(src: Path, store: Path, key: str) -> tuple[dict, bool]:
    """Copy ``src`` to ``store/key`` unless it is there already; its manifest entry.

    A file named by its checksum that is already in the store with the right size
    is not read again: that is what makes a run cheap. Anything else is copied,
    hashed on the way, and renamed into place only when complete.
    """
    target = store / _safe_key(key)
    name = PurePosixPath(key).name
    size = src.stat().st_size
    if _SHA_NAME.fullmatch(name) and target.is_file() and target.stat().st_size == size:
        return {"sha256": name[:64], "size": size}, False
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    h, size = hashlib.sha256(), 0
    try:
        with open(src, "rb") as fin, open(part, "wb") as fout:
            for chunk in iter(lambda: fin.read(1 << 20), b""):
                h.update(chunk)
                fout.write(chunk)
                size += len(chunk)
            fout.flush()
            os.fsync(fout.fileno())
        part.chmod(0o444)  # shared by many backups: never edited in place
        os.replace(part, target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return {"sha256": h.hexdigest(), "size": size}, True


def _file_store(manifest: dict, archive: Path) -> Path | None:
    """The shared folder a format-2 backup's files are in, or None if they're in the zip."""
    name = manifest.get("file_store")
    if name is None:
        return None
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        raise BackupError(f"Unsafe file_store: {name!r}")
    store = Path(archive).parent / name
    if not store.is_dir():
        raise BackupError(
            f"This backup keeps its files in {store}, which is missing: "
            f"copy that folder along with {Path(archive).name}"
        )
    return store


def _open_file(zf: zipfile.ZipFile, store: Path | None, key: str):
    if store is None:
        return zf.open(f"files/{key}")
    try:
        return open(store / _safe_key(key), "rb")
    except FileNotFoundError:
        raise BackupError(f"{store / key} is missing from the backup's file store") from None


# --- read -----------------------------------------------------------------------------


def read_manifest(zf: zipfile.ZipFile) -> dict:
    try:
        manifest = json.loads(zf.read("manifest.json"))
    except KeyError:
        raise BackupError("Not a recipes backup: manifest.json is missing") from None
    if manifest.get("format") != FORMAT:
        raise BackupError("Not a recipes backup")
    if manifest.get("format_version", 0) > FORMAT_VERSION:
        raise BackupError(f"Backup format {manifest['format_version']} is newer than this tool supports")
    for key in manifest.get("files", {}):
        _safe_key(key)
    return manifest


def verify_backup(path: Path) -> dict:
    """Check every file checksum and row count in the archive; return the manifest."""
    with zipfile.ZipFile(path) as zf:
        manifest = read_manifest(zf)
        for name, info in manifest["tables"].items():
            with zf.open(f"data/{name}.jsonl") as f:
                n = sum(1 for _ in f)
            if n != info["rows"]:
                raise BackupError(f"data/{name}.jsonl has {n} rows, the manifest says {info['rows']}")
        store = _file_store(manifest, path)
        for key, info in manifest["files"].items():
            with _open_file(zf, store, key) as f:
                if _sha256(f) != (info["sha256"], info["size"]):
                    raise BackupError(f"files/{key} is damaged (checksum mismatch)")
    return manifest


# --- restore --------------------------------------------------------------------------


def _migrate_to(conn: Connection, cfg, target: str) -> None:
    from alembic import command
    from alembic.migration import MigrationContext
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    try:
        script.get_revision(target)
    except Exception:
        raise BackupError(
            f"The backup's schema revision {target!r} is unknown to this code; restore it with a newer version"
        ) from None
    current = MigrationContext.configure(conn).get_current_revision()
    if current == target:
        return
    if current is not None and target in {r.revision for r in script.iterate_revisions(current, "base")}:
        command.downgrade(cfg, target)
    else:
        command.upgrade(cfg, target)


def _truncate(conn: Connection) -> None:
    from sqlalchemy import text

    tables = _reflect(conn)
    if tables:
        conn.execute(text("TRUNCATE " + ", ".join(f'"{t.name}"' for t in tables)))


def _row_count(conn: Connection) -> int:
    from sqlalchemy import select, text

    return sum(conn.scalar(select(text("count(*)")).select_from(t)) for t in _reflect(conn))


def _load_rows(conn: Connection, zf: zipfile.ZipFile, manifest: dict) -> None:
    from sqlalchemy import bindparam, select, text
    from sqlalchemy.sql.ddl import sort_tables_and_constraints

    tables = {t.name: t for t in _reflect(conn)}
    expected = {name: info["columns"] for name, info in manifest["tables"].items()}
    actual = {name: [c.name for c in t.columns] for name, t in tables.items()}
    if {k: set(v) for k, v in expected.items()} != {k: set(v) for k, v in actual.items()}:
        raise BackupError(
            f"The schema at revision {manifest['schema_revision']} doesn't match the backup's tables"
        )

    # Deferrable constraints are checked at commit, so they don't constrain the insert
    # order. Other foreign keys that form a cycle, or point at their own table, are
    # filled in by an UPDATE once every row exists.
    conn.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    ordered = sort_tables_and_constraints(
        tables.values(), filter_fn=lambda fk: True if fk.deferrable else None
    )
    late = [fk for t, fks in ordered if t is None for fk in fks if not fk.deferrable]
    late += [
        fk for t in tables.values() for fk in t.foreign_key_constraints
        if fk.referred_table is t and not fk.deferrable
    ]
    late_cols: dict[str, set[str]] = {}
    for fk in late:
        late_cols.setdefault(fk.parent.name, set()).update(c.name for c in fk.columns if not c.primary_key)

    pending: list[tuple[Table, list[dict]]] = []
    for table, _ in ordered:
        if table is None:
            continue
        decoders = {c.name: d for c in table.columns if (d := _decoder(c))}
        later = late_cols.get(table.name, set())
        pk = [c.name for c in table.primary_key.columns]
        if later and not pk:
            raise BackupError(f"Can't restore {table.name}: it has no primary key")
        updates, batch = [], []
        with zf.open(f"data/{table.name}.jsonl") as f:
            for line in f:
                row = json.loads(line)
                for name, decode in decoders.items():
                    if row.get(name) is not None:
                        row[name] = decode(row[name])
                if later and any(row.get(c) is not None for c in later):
                    updates.append({**{f"_pk_{c}": row[c] for c in pk}, **{c: row[c] for c in later}})
                    row |= dict.fromkeys(later)
                batch.append(row)
                if len(batch) >= BATCH:
                    conn.execute(table.insert(), batch)
                    batch = []
        if batch:
            conn.execute(table.insert(), batch)
        if updates:
            pending.append((table, updates))

    for table, updates in pending:
        pk = [c.name for c in table.primary_key.columns]
        stmt = table.update().where(*(table.c[c] == bindparam(f"_pk_{c}") for c in pk))
        # Fill in the keys without firing triggers such as recipe.updated_at. ALTER TABLE
        # refuses while deferred checks are queued, so run those first.
        triggers = conn.scalar(
            text("SELECT count(*) FROM pg_trigger WHERE tgrelid = CAST(:t AS regclass) AND NOT tgisinternal"),
            {"t": f'"{table.name}"'},
        )
        if triggers:
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            conn.execute(text(f'ALTER TABLE "{table.name}" DISABLE TRIGGER USER'))
        for i in range(0, len(updates), BATCH):
            conn.execute(stmt, updates[i : i + BATCH])
        if triggers:
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            conn.execute(text(f'ALTER TABLE "{table.name}" ENABLE TRIGGER USER'))

    for name, info in manifest["tables"].items():
        n = conn.scalar(select(text("count(*)")).select_from(tables[name]))
        if n != info["rows"]:
            raise BackupError(f"Restored {n} rows into {name}, expected {info['rows']}")


def _restore_files(zf: zipfile.ZipFile, manifest: dict, asset_root: Path, store: Path | None) -> int:
    written = 0
    for key, info in manifest["files"].items():
        target = asset_root / _safe_key(key)
        if target.is_file():
            with open(target, "rb") as f:
                if _sha256(f) == (info["sha256"], info["size"]):
                    continue
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        with _open_file(zf, store, key) as src, open(part, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        with open(part, "rb") as f:
            if _sha256(f) != (info["sha256"], info["size"]):
                part.unlink()
                raise BackupError(f"files/{key} is damaged (checksum mismatch)")
        os.replace(part, target)
        written += 1
    return written


def restore_backup(
    engine: Engine,
    path: Path,
    *,
    asset_root: Path | None = None,
    replace: bool = False,
) -> dict:
    """Restore a backup into ``engine``'s database and the asset directory.

    The database must have no schema yet, or ``replace`` must be set, in which case
    all of its rows are replaced. Files already in the asset directory stay; files
    from the backup are added (or overwritten if their content differs).
    Returns a summary; for a database-only backup, ``files_missing`` in it says how
    many files the restored rows refer to that aren't in the asset directory.
    """
    from alembic import command
    from alembic.migration import MigrationContext
    from sqlalchemy import text

    from recipes.storage.migrate import alembic_config

    asset_root = Path(asset_root or files.asset_dir())
    with zipfile.ZipFile(path) as zf:
        manifest = read_manifest(zf)
        store = _file_store(manifest, path)  # fail before touching the database
        with engine.connect() as conn, conn.begin():
            cfg = alembic_config(conn)
            if MigrationContext.configure(conn).get_current_revision() is not None or _reflect(conn):
                if not replace:
                    n = _row_count(conn)
                    raise BackupError(
                        f"The database already has a schema ({n} rows, including reference data "
                        "from the migrations). Restoring replaces all of it: pass --replace"
                    )
                _truncate(conn)
            _migrate_to(conn, cfg, manifest["schema_revision"])
            _truncate(conn)  # reference data inserted by the migrations comes from the backup instead
            _load_rows(conn, zf, manifest)
            # Newer migrations may alter these tables, which PostgreSQL refuses while
            # the deferred checks on the loaded rows are still queued: run those now.
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            command.upgrade(cfg, "head")
            head = MigrationContext.configure(conn).get_current_revision()
            # Files go first: if the commit then fails, the extra files are harmless.
            written = _restore_files(zf, manifest, asset_root, store)
            missing = 0
            if manifest.get("database_only"):
                missing = sum(not (asset_root / key).is_file() for key in _object_keys(conn))
    return {
        "schema_revision": manifest["schema_revision"],
        "upgraded_to": head,
        "rows": sum(t["rows"] for t in manifest["tables"].values()),
        "files": len(manifest["files"]),
        "files_written": written,
        "database_only": bool(manifest.get("database_only")),
        "files_missing": missing,
    }


# --- command line ---------------------------------------------------------------------


def _summary(manifest: dict) -> str:
    rows = sum(t["rows"] for t in manifest["tables"].values())
    if manifest.get("database_only"):
        stored = "stored files not included"
    else:
        size = sum(f["size"] for f in manifest["files"].values())
        stored = f"{len(manifest['files'])} files ({size / 1e6:.1f} MB)"
    lines = [
        f"created {manifest['created_at']}, schema revision {manifest['schema_revision']}",
        f"{rows} rows in {len(manifest['tables'])} tables, {stored}",
    ]
    lines += [f"  {name:<36} {t['rows']:>7}" for name, t in manifest["tables"].items()]
    if manifest.get("missing_files"):
        lines.append(f"{len(manifest['missing_files'])} file(s) were missing when the backup was taken")
    return "\n".join(lines)


# --- rotate ---------------------------------------------------------------------------


@dataclass
class Rotation:
    path: Path
    manifest: dict
    removed: list[Path]
    #: Files copied into the store by this run, and deleted from it because no
    #: remaining backup needs them.
    copied: int
    swept: int


def rotate(engine: Engine, directory: Path, keep: int, *, now: datetime | None = None) -> Rotation:
    """Write a new backup into ``directory``, then delete all but the newest ``keep``.

    Files go to the shared ``directory/files/`` store (see the module docstring).
    Old backups are removed only after the new one is complete, so a failed run
    deletes nothing. A lock file stops two runs (the timer and a manual one) from
    overlapping.
    """
    if keep < 1:
        raise BackupError("backup.keep must be at least 1")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / ".rotate.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError(f"another backup is already running in {directory}") from None
        store = directory / FILE_STORE
        # Leftovers of a run that was killed outright (power loss, OOM kill).
        for part in [*directory.glob("recipes-backup-*.zip.part"), *store.rglob("*.part")]:
            part.unlink(missing_ok=True)
        out = directory / default_name(now)
        manifest = create_backup(engine, out, file_store=store)
        # The timestamp in the name orders them; mtimes change when files are copied.
        backups = sorted(p for p in directory.iterdir() if NAME.fullmatch(p.name) and p.is_file())
        removed = backups[:-keep]
        for old in removed:
            old.unlink(missing_ok=True)
        swept = _sweep(store, backups[-keep:])
    return Rotation(out, manifest, removed, manifest["files_copied"], swept)


def _sweep(store: Path, backups: list[Path]) -> int:
    """Delete the files in ``store`` that none of ``backups`` lists; how many.

    If any backup can't be read, nothing is deleted: a file it needs might go.
    """
    needed: set[str] = set()
    for archive in backups:
        try:
            with zipfile.ZipFile(archive) as zf:
                manifest = read_manifest(zf)
        except (BackupError, zipfile.BadZipFile, OSError) as exc:
            print(f"warning: {archive.name} can't be read ({exc}); not deleting from {store}", file=sys.stderr)
            return 0
        if manifest.get("file_store") == store.name:
            needed.update(manifest["files"])
    swept = 0
    for path in store.rglob("*"):
        if path.is_file() and path.relative_to(store).as_posix() not in needed:
            path.unlink()
            swept += 1
    return swept


def add_arguments(ap: argparse.ArgumentParser) -> None:
    """Add the backup subcommands to ``ap`` (``recipes backup``)."""
    sub = ap.add_subparsers(dest="backup_command", required=True, metavar="COMMAND")
    p = sub.add_parser("create", help="write the database and its files to a zip archive")
    p.add_argument("path", nargs="?", help="default: recipes-backup-<UTC timestamp>.zip "
                   "(recipes-db-<UTC timestamp>.zip with --database-only)")
    p = p.add_mutually_exclusive_group()
    p.add_argument("--database-only", action="store_true",
                   help="leave out the stored files (originals and photos)")
    p.add_argument("--allow-missing-files", action="store_true",
                   help="back up even if some stored files can't be found")
    p = sub.add_parser("info", help="show what an archive contains")
    p.add_argument("path")
    p.add_argument("--verify", action="store_true", help="also check every checksum and row count")
    p = sub.add_parser("restore", help="load an archive into database.url and storage.asset_dir")
    p.add_argument("path")
    p.add_argument("--replace", action="store_true", help="replace everything already in the database")
    p = sub.add_parser("apply", help="write edits made to an unpacked backup's JSON back to the database")
    p.add_argument("path", metavar="EDITED", help="the edited backup: a folder with manifest.json and data/, or a zip")
    p.add_argument("--base", required=True, metavar="ORIGINAL", help="the same backup before the edits (zip or folder)")
    p.add_argument("--write", action="store_true", help="write the changes; without this they are only listed")
    p.add_argument("--all", action="store_true", help="list every change, not just the first 20 per table")
    sub.add_parser("rotate", help="write a backup into backup.dir and keep only the newest backup.keep")


def run(args: argparse.Namespace) -> int:
    from recipes.storage.db import make_engine

    try:
        if args.backup_command == "create":
            path = Path(args.path or default_name(database_only=args.database_only))
            manifest = create_backup(make_engine(), path, allow_missing_files=args.allow_missing_files,
                                     database_only=args.database_only)
            print(f"wrote {path} ({path.stat().st_size / 1e6:.1f} MB)\n{_summary(manifest)}")
        elif args.backup_command == "rotate":
            from recipes import config

            settings = config.get().backup
            r = rotate(make_engine(), settings.dir, settings.keep)
            print(f"wrote {r.path} ({r.path.stat().st_size / 1e6:.1f} MB), "
                  f"copied {r.copied} new file(s) to {r.path.parent / FILE_STORE}\n{_summary(r.manifest)}")
            if r.removed:
                print(f"removed {len(r.removed)} older backup(s): {', '.join(p.name for p in r.removed)}"
                      f" and {r.swept} file(s) no backup needs any more")
        elif args.backup_command == "apply":
            from recipes.backup_apply import apply_backup, report

            plan = apply_backup(make_engine(), Path(args.path), Path(args.base), write=args.write)
            print("\n".join(report(plan, everything=args.all)))
            if plan.conflicts:
                print("nothing was written: change the edited files to the database's value or resolve it "
                      "in the web interface, then run this again", file=sys.stderr)
                return 1
            if plan.changes:
                print(f"wrote {len(plan.changes)} change(s)" if args.write
                      else "nothing was written yet: add --write to apply this")
        elif args.backup_command == "info":
            if args.verify:
                manifest = verify_backup(Path(args.path))
            else:
                with zipfile.ZipFile(args.path) as zf:
                    manifest = read_manifest(zf)
            print(_summary(manifest) + ("\nverified: all checksums and row counts match" if args.verify else ""))
        else:
            r = restore_backup(make_engine(), Path(args.path), replace=args.replace)
            rows = f"restored {r['rows']} rows (schema {r['schema_revision']}, now at {r['upgraded_to']})"
            if r["database_only"]:
                print(f"{rows}; the backup has no stored files")
                if r["files_missing"]:
                    print(f"warning: {r['files_missing']} stored file(s) the database refers to are missing "
                          f"from {files.asset_dir()}", file=sys.stderr)
            else:
                print(f"{rows} and {r['files']} files ({r['files_written']} written to {files.asset_dir()})")
    except (BackupError, zipfile.BadZipFile, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    from recipes.cli import main

    raise SystemExit(main(["backup", *sys.argv[1:]]))
