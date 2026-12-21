"""Back up and restore the recipe store: every database row plus the stored files.

    uv run python -m recipes.backup create [recipes-backup.zip]
    uv run python -m recipes.backup info recipes-backup.zip [--verify]
    uv run python -m recipes.backup restore recipes-backup.zip [--replace]

The archive is a plain zip file:

    manifest.json          format, schema revision, tables and columns, row counts, file checksums
    data/<table>.jsonl     one JSON object per row
    files/<object key>     every file named by recipe_asset.object_key (copied from $ASSET_DIR)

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
import hashlib
import json
import os
import shutil
import sys
import uuid
import zipfile
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path, PurePosixPath

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, MetaData, Table, bindparam, select, text
from sqlalchemy.sql.ddl import sort_tables_and_constraints

from recipes.storage import files
from recipes.storage.db import make_engine
from recipes.storage.models import RecipeAsset

FORMAT = "recipes-backup"
FORMAT_VERSION = 1
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
SKIP_TABLES = {"alembic_version"}
BATCH = 1000


class BackupError(Exception):
    pass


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
) -> dict:
    """Write a backup of the database and its files to ``out``; return the manifest."""
    out = Path(out)
    asset_root = Path(asset_root or files.asset_dir())
    part = out.with_name(out.name + ".part")
    manifest: dict = {"format": FORMAT, "format_version": FORMAT_VERSION}
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            # One snapshot for every table, so the rows are consistent with each other.
            with engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn, conn.begin():
                conn.execute(text("SET TRANSACTION READ ONLY"))
                revision = MigrationContext.configure(conn).get_current_revision()
                if revision is None:
                    raise BackupError("The database has no schema (run `alembic upgrade head`)")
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
                keys = sorted(set(conn.scalars(select(RecipeAsset.object_key))))

            # Files are content-addressed and written before their rows, so every key
            # in the snapshot already exists unless someone removed it.
            manifest["files"], missing = {}, []
            for key in keys:
                src = asset_root / _safe_key(key)
                if not src.is_file():
                    missing.append(key)
                    continue
                h, size = hashlib.sha256(), 0
                with open(src, "rb") as fin, zf.open(f"files/{key}", "w", force_zip64=True) as fout:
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
    return manifest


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
        for key, info in manifest["files"].items():
            with zf.open(f"files/{key}") as f:
                if _sha256(f) != (info["sha256"], info["size"]):
                    raise BackupError(f"files/{key} is damaged (checksum mismatch)")
    return manifest


# --- restore --------------------------------------------------------------------------


def alembic_config(connection: Connection | None = None) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.attributes["connection"] = connection
    return cfg


def _migrate_to(conn: Connection, cfg: Config, target: str) -> None:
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
    tables = _reflect(conn)
    if tables:
        conn.execute(text("TRUNCATE " + ", ".join(f'"{t.name}"' for t in tables)))


def _row_count(conn: Connection) -> int:
    return sum(conn.scalar(select(text("count(*)")).select_from(t)) for t in _reflect(conn))


def _load_rows(conn: Connection, zf: zipfile.ZipFile, manifest: dict) -> None:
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


def _restore_files(zf: zipfile.ZipFile, manifest: dict, asset_root: Path) -> int:
    written = 0
    for key, info in manifest["files"].items():
        target = asset_root / _safe_key(key)
        if target.is_file():
            with open(target, "rb") as f:
                if _sha256(f) == (info["sha256"], info["size"]):
                    continue
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        with zf.open(f"files/{key}") as src, open(part, "wb") as dst:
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
    Returns a summary.
    """
    asset_root = Path(asset_root or files.asset_dir())
    with zipfile.ZipFile(path) as zf:
        manifest = read_manifest(zf)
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
            command.upgrade(cfg, "head")
            head = MigrationContext.configure(conn).get_current_revision()
            # Files go first: if the commit then fails, the extra files are harmless.
            written = _restore_files(zf, manifest, asset_root)
    return {
        "schema_revision": manifest["schema_revision"],
        "upgraded_to": head,
        "rows": sum(t["rows"] for t in manifest["tables"].values()),
        "files": len(manifest["files"]),
        "files_written": written,
    }


# --- command line ---------------------------------------------------------------------


def _summary(manifest: dict) -> str:
    rows = sum(t["rows"] for t in manifest["tables"].values())
    size = sum(f["size"] for f in manifest["files"].values())
    lines = [
        f"created {manifest['created_at']}, schema revision {manifest['schema_revision']}",
        f"{rows} rows in {len(manifest['tables'])} tables, {len(manifest['files'])} files ({size / 1e6:.1f} MB)",
    ]
    lines += [f"  {name:<36} {t['rows']:>7}" for name, t in manifest["tables"].items()]
    if manifest.get("missing_files"):
        lines.append(f"{len(manifest['missing_files'])} file(s) were missing when the backup was taken")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m recipes.backup", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("create", help="write the database and its files to a zip archive")
    p.add_argument("path", nargs="?", help="default: recipes-backup-<UTC timestamp>.zip")
    p.add_argument("--allow-missing-files", action="store_true",
                   help="back up even if some stored files can't be found")
    p = sub.add_parser("info", help="show what an archive contains")
    p.add_argument("path")
    p.add_argument("--verify", action="store_true", help="also check every checksum and row count")
    p = sub.add_parser("restore", help="load an archive into $DATABASE_URL and $ASSET_DIR")
    p.add_argument("path")
    p.add_argument("--replace", action="store_true", help="replace everything already in the database")
    args = ap.parse_args(argv)

    try:
        if args.cmd == "create":
            path = Path(args.path or f"recipes-backup-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.zip")
            manifest = create_backup(make_engine(), path, allow_missing_files=args.allow_missing_files)
            print(f"wrote {path} ({path.stat().st_size / 1e6:.1f} MB)\n{_summary(manifest)}")
        elif args.cmd == "info":
            if args.verify:
                manifest = verify_backup(Path(args.path))
            else:
                with zipfile.ZipFile(args.path) as zf:
                    manifest = read_manifest(zf)
            print(_summary(manifest) + ("\nverified: all checksums and row counts match" if args.verify else ""))
        else:
            r = restore_backup(make_engine(), Path(args.path), replace=args.replace)
            print(
                f"restored {r['rows']} rows (schema {r['schema_revision']}, now at {r['upgraded_to']}) "
                f"and {r['files']} files ({r['files_written']} written to {files.asset_dir()})"
            )
    except (BackupError, zipfile.BadZipFile, FileNotFoundError) as exc:
        sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
