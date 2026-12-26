"""Apply edits made to a database-only backup back to the live database.

    recipes backup apply EDITED --base ORIGINAL [--write]

Unlike ``restore``, which replaces every row, this is a three-way merge. What
differs between ``ORIGINAL`` (the backup as it was taken) and ``EDITED`` (a copy
whose ``data/*.jsonl`` files were changed) is what the user did; only that is
written. Rows and columns the user left alone keep whatever the live database
holds now, including changes made since the backup.

Each edit is checked against the live row: if it still holds the original value the
edit applies, if it already holds the edited one there is nothing to do, and
anything else is a conflict. One conflict stops the whole run. Everything happens
in one transaction, and at the end the database is read again and must equal the
old contents plus exactly the planned changes, so a cascading delete can't remove
rows the user didn't.

Both arguments are a zip or a folder holding ``manifest.json`` and ``data/``.
Swapping them undoes an applied edit.
"""

from __future__ import annotations

import json
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING

from recipes.backup import BackupError, _decoder, _encode, _reflect, _schema_revision, read_manifest

# As in recipes.backup: SQLAlchemy loads inside the functions that use it.
if TYPE_CHECKING:
    from sqlalchemy import Connection, Engine, Table

#: Maintained by a trigger: never an edit, never a conflict.
IGNORED = {"recipe": {"updated_at"}}
#: These describe a stored file, which a database-only backup doesn't hold.
FILE_TABLE = "recipe_asset"
FILE_COLUMNS = {"object_key", "checksum", "file_size_bytes"}
LOCK_TIMEOUT = "10s"

Key = tuple
Rows = dict[str, dict[Key, dict]]  # table -> primary key -> row


@dataclass
class Change:
    table: str
    kind: str  # insert | update | delete
    key: Key
    #: insert: the whole row. update: the new values. delete: empty.
    values: dict = field(default_factory=dict)
    #: update: the values being replaced.
    before: dict = field(default_factory=dict)


@dataclass
class Plan:
    changes: list[Change] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    #: Edits the live database already has.
    already: int = 0
    base: Rows = field(default_factory=dict)
    edited: Rows = field(default_factory=dict)
    live: Rows = field(default_factory=dict)


# --- reading --------------------------------------------------------------------------


def _read(path: Path) -> tuple[dict, dict[str, list[str]]]:
    """The manifest and each table's lines, from a zip or a folder."""
    path, zf = Path(path), None
    if path.is_dir():
        try:
            manifest = json.loads((path / "manifest.json").read_text("utf-8"))
        except FileNotFoundError:
            raise BackupError(f"{path} is not an unpacked backup: manifest.json is missing") from None
        except json.JSONDecodeError as exc:
            raise BackupError(f"{path / 'manifest.json'}: {exc}") from None
        if manifest.get("format") != "recipes-backup":
            raise BackupError(f"{path} is not a recipes backup")

        def text(table):
            return (path / "data" / f"{table}.jsonl").read_text("utf-8")
    else:
        zf = zipfile.ZipFile(path)
        manifest = read_manifest(zf)

        def text(table):
            return zf.read(f"data/{table}.jsonl").decode("utf-8")
    lines = {}
    for table in manifest["tables"]:
        try:
            # Not splitlines(): that also breaks at characters JSON strings may hold.
            lines[table] = text(table).split("\n")
        except (FileNotFoundError, KeyError):
            raise BackupError(f"{path}: data/{table}.jsonl is missing") from None
        except UnicodeDecodeError as exc:
            raise BackupError(f"{path}: data/{table}.jsonl is not UTF-8 ({exc})") from None
    if zf is not None:
        zf.close()
    return manifest, lines


def _convert(column, value):
    """A JSON value as the Python value the column holds, or ValueError."""
    if value is None:
        if not column.nullable:
            raise ValueError("can't be null")
        return None
    kind = column.type.python_type
    if kind is Decimal and isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)  # 0.5 written without quotes
    if kind in (bool, int) and type(value) is not kind:
        raise ValueError(f"must be {'true or false' if kind is bool else 'a whole number'}")
    if kind not in (bool, int) and not isinstance(value, str):
        raise ValueError("must be text in quotes")
    decode = _decoder(column)
    try:
        value = decode(value) if decode else value
    except (ValueError, InvalidOperation):
        raise ValueError(f"is not a valid {'number' if kind is Decimal else kind.__name__}") from None
    if isinstance(value, Decimal) and not value.is_finite():
        raise ValueError("is not a valid number")
    if isinstance(value, datetime) and value.tzinfo is None:
        raise ValueError("needs a time zone")
    return value


def _parse(path: Path, tables: dict[str, Table], lines: dict[str, list[str]]) -> Rows:
    problems: list[str] = []
    out: Rows = {}
    for name, table in tables.items():
        columns = {c.name: c for c in table.columns}
        pk = [c.name for c in table.primary_key.columns]
        rows = out[name] = {}
        for n, line in enumerate(lines[name], 1):
            if not line.strip():
                continue
            where = f"{path}: data/{name}.jsonl line {n}"
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                problems.append(f"{where}: {exc.msg} (column {exc.colno})")
                continue
            if not isinstance(raw, dict) or set(raw) != set(columns):
                got = set(raw) if isinstance(raw, dict) else set()
                problems.append(f"{where}: missing {sorted(set(columns) - got)}, unknown {sorted(got - set(columns))}")
                continue
            row = {}
            for col, value in raw.items():
                try:
                    row[col] = _convert(columns[col], value)
                except ValueError as exc:
                    problems.append(f"{where}: {col} {exc}")
            if len(row) < len(raw):
                continue
            key = tuple(row[c] for c in pk)
            if key in rows:
                problems.append(f"{where}: {'/'.join(map(str, key))} is there twice")
            rows[key] = row
    if problems:
        more = f"\n… and {len(problems) - 20} more" if len(problems) > 20 else ""
        raise BackupError("the files can't be read:\n" + "\n".join(problems[:20]) + more)
    return out


def _read_live(conn: Connection, tables: dict[str, Table]) -> Rows:
    from sqlalchemy import select

    out: Rows = {}
    for name, table in tables.items():
        pk = [c.name for c in table.primary_key.columns]
        rows = out[name] = {}
        for r in conn.execute(select(table)).mappings():
            # Through JSON and back, so values compare the same way as the files'.
            raw = json.loads(json.dumps(dict(r), default=_encode))
            row = {c.name: _convert(c, raw[c.name]) for c in table.columns}
            rows[tuple(row[c] for c in pk)] = row
    return out


# --- planning -------------------------------------------------------------------------


def _differs(table: str, a: dict, b: dict) -> list[str]:
    ignored = IGNORED.get(table, ())
    return [c for c in a if c not in ignored and a[c] != b[c]]


def make_plan(base: Rows, edited: Rows, live: Rows) -> Plan:
    plan = Plan(base=base, edited=edited, live=live)

    def conflict(table, key, why):
        plan.conflicts.append(f"{table} {_label(plan, table, key)} [{'/'.join(map(str, key))}]: {why}")

    for table, old in base.items():
        new, now = edited[table], live[table]
        for key in [*old, *(k for k in new if k not in old)]:
            o, n, l = old.get(key), new.get(key), now.get(key)
            if o == n or (o and n and not _differs(table, o, n)):
                continue
            if table == FILE_TABLE and (not (o and n) or FILE_COLUMNS & set(_differs(table, o, n))):
                conflict(table, key, "files can't be added, removed or replaced here; use the web interface")
            elif o is None:
                if l is None:
                    plan.changes.append(Change(table, "insert", key, dict(n)))
                elif _differs(table, n, l):
                    conflict(table, key, "added here, but the database already has a different row with this id")
                else:
                    plan.already += 1
            elif n is None:
                if l is None:
                    plan.already += 1
                elif changed := _differs(table, o, l):
                    conflict(table, key, f"deleted here, but changed in the database since the backup ({', '.join(changed)})")
                else:
                    plan.changes.append(Change(table, "delete", key))
            elif l is None:
                conflict(table, key, "changed here, but deleted from the database since the backup")
            else:
                values, clash = {}, False
                for c in _differs(table, o, n):
                    if l[c] == n[c]:
                        continue
                    if l[c] != o[c]:
                        clash = True
                        conflict(table, key, f"{c} was {_show(o[c])}, is {_show(n[c])} here "
                                 f"but {_show(l[c])} in the database")
                    values[c] = n[c]
                if clash:
                    continue
                if values:
                    plan.changes.append(Change(table, "update", key, values, {c: l[c] for c in values}))
                else:
                    plan.already += 1
    return plan


# --- writing --------------------------------------------------------------------------


def _ordered(tables: dict[str, Table], changes: list[Change]) -> list[Change]:
    """A good first order: insert parents first, repoint references, delete children first."""
    from sqlalchemy.sql.ddl import sort_tables_and_constraints

    rank = {t.name: i for i, (t, _) in enumerate(
        (t, f) for t, f in sort_tables_and_constraints(tables.values()) if t is not None)}
    phase = {"insert": 0, "update": 1, "delete": 2}
    return sorted(changes, key=lambda c: (
        phase[c.kind],
        rank[c.table] if c.kind == "insert" else -rank[c.table],
        # A position has at most one default: clear the old one before setting the new.
        c.values.get("is_default") is True,
    ))


def _execute(conn: Connection, tables: dict[str, Table], plan: Plan) -> None:
    """Run every change. One that a constraint refuses is tried again after the others:
    "rename A to B" has to wait for "delete B", and so on."""
    from sqlalchemy.exc import DBAPIError, IntegrityError

    pending = _ordered(tables, plan.changes)
    while pending:
        refused: list[tuple[Change, str]] = []
        for change in pending:
            table = tables[change.table]
            where = [c == v for c, v in zip(table.primary_key.columns, change.key)]
            stmt = {
                "insert": lambda: table.insert().values(change.values),
                "update": lambda: table.update().where(*where).values(change.values),
                "delete": lambda: table.delete().where(*where),
            }[change.kind]()
            try:
                with conn.begin_nested():
                    done = conn.execute(stmt).rowcount
            except IntegrityError as exc:
                refused.append((change, _reason(exc)))
                continue
            except DBAPIError as exc:
                raise BackupError(f"{_describe(plan, change)}: {_reason(exc)}") from None
            # A delete may find its row gone already, with the parent it belonged to.
            if done != 1 and change.kind == "update":
                raise BackupError(f"{_describe(plan, change)}: the row was removed along with its parent")
        if len(refused) == len(pending):
            details = "\n".join(f"  {_describe(plan, c)}: {why}" for c, why in refused[:20])
            raise BackupError(f"the database refuses {len(refused)} change(s); nothing was written:\n{details}")
        pending = [c for c, _ in refused]


def _reason(exc) -> str:
    diag = getattr(exc.orig, "diag", None)
    parts = [getattr(diag, "message_primary", None), getattr(diag, "message_detail", None)]
    return " ".join(p for p in parts if p) or str(exc.orig)


def _verify(plan: Plan, after: Rows) -> None:
    """The database must hold exactly what it held before, plus the plan."""
    expected = {t: dict(rows) for t, rows in plan.live.items()}
    for c in plan.changes:
        if c.kind == "delete":
            del expected[c.table][c.key]
        elif c.kind == "insert":
            expected[c.table][c.key] = c.values
        else:
            expected[c.table][c.key] = {**expected[c.table][c.key], **c.values}
    wrong = []
    for table, rows in expected.items():
        for key in rows.keys() | after[table].keys():
            a, b = rows.get(key), after[table].get(key)
            if a and b and not _differs(table, a, b):
                continue
            what = "would be removed too" if b is None else "would change too"
            wrong.append(f"  {table} {_label(plan, table, key)} [{'/'.join(map(str, key))}] {what}")
    if wrong:
        more = f"\n  … and {len(wrong) - 20} more" if len(wrong) > 20 else ""
        raise BackupError(
            "the changes would affect rows that weren't edited; nothing was written. "
            "Delete or repoint these rows as well:\n" + "\n".join(wrong[:20]) + more
        )


def apply_backup(engine: Engine, edited: Path, base: Path, *, write: bool = False) -> Plan:
    """Compare ``edited`` with ``base`` and the database; with ``write``, apply the changes.

    A plan with conflicts is returned without writing anything.
    """
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError, OperationalError

    base_manifest, base_lines = _read(base)
    manifest, lines = _read(edited)
    with engine.connect().execution_options(isolation_level="READ COMMITTED" if write else "REPEATABLE READ") as conn:
        with conn.begin():
            if not write:
                conn.execute(text("SET TRANSACTION READ ONLY"))
            revision = _schema_revision(conn)
            for path, found in ((base, base_manifest["schema_revision"]), (edited, manifest["schema_revision"])):
                if found != revision:
                    raise BackupError(f"{path} has schema revision {found}, the database {revision}: take a new "
                                      "backup and edit that, or move the database to the same revision")
            tables = {t.name: t for t in _reflect(conn)}
            for path, m in ((base, base_manifest), (edited, manifest)):
                if set(m["tables"]) != set(tables):
                    raise BackupError(f"{path} doesn't hold the same tables as the database")
            if write:
                # Nobody may write between the comparison and the commit. Reading still works.
                conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
                try:
                    conn.execute(text("LOCK TABLE " + ", ".join(f'"{t}"' for t in tables)
                                      + " IN SHARE ROW EXCLUSIVE MODE"))
                except OperationalError:
                    raise BackupError("the database is busy; try again in a moment") from None
            plan = make_plan(_parse(base, tables, base_lines), _parse(edited, tables, lines), _read_live(conn, tables))
            if not write or plan.conflicts or not plan.changes:
                return plan
            _execute(conn, tables, plan)
            try:
                conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            except DBAPIError as exc:
                raise BackupError(f"the edited data is inconsistent; nothing was written: {_reason(exc)}") from None
            _verify(plan, _read_live(conn, tables))
    return plan


# --- output ---------------------------------------------------------------------------


def _show(value) -> str:
    if isinstance(value, Decimal):
        return f"{value:f}"
    if isinstance(value, str):
        return repr(value if len(value) <= 80 else value[:77] + "…")
    return "nothing" if value is None else str(value)


def _find(plan: Plan, table: str, key: Key) -> dict | None:
    return next((r for rows in (plan.edited, plan.base, plan.live) if (r := rows[table].get(key))), None)


#: How a row without a name is described: through these columns, outermost first.
_PARENTS = {
    "configuration_ingredient_option": [("position_id", "configuration_ingredient_position"), ("ingredient_id", "ingredient")],
    "configuration_ingredient_position": [("configuration_id", "recipe_configuration")],
    "recipe_configuration": [("recipe_id", "recipe")],
    "recipe_instruction": [("recipe_id", "recipe")],
    "recipe_tag": [("recipe_id", "recipe"), ("tag_id", "tag")],
    "ingredient_alias": [("ingredient_id", "ingredient")],
}
#: What the reference columns point at, to show names instead of ids.
_REFERENCES = {
    "ingredient_id": "ingredient", "unit_id": "unit", "tag_id": "tag", "category_id": "tag_category",
    "recipe_id": "recipe", "default_configuration_id": "recipe_configuration", "source_id": FILE_TABLE,
    "image_id": FILE_TABLE, "configuration_id": "recipe_configuration",
    "position_id": "configuration_ingredient_position",
}


def _label(plan: Plan, table: str, key: Key) -> str:
    row = _find(plan, table, key)
    if row is None:
        return "(unknown)"
    parts = [_label(plan, t, (row[c],)) for c, t in _PARENTS.get(table, ())]
    if table in ("configuration_ingredient_position", "recipe_instruction"):
        parts.append(f"#{row['sort_order'] + 1}")
    own = row.get("name") or row.get("alias") or row.get("original_filename")
    return " / ".join([*parts, *([own] if own else [])]) or "/".join(map(str, key))


def _value(plan: Plan, table: str, column: str, value) -> str:
    target = table if column == "parent_id" else _REFERENCES.get(column)
    return _show(value) if value is None or target is None else _label(plan, target, (value,))


def _describe(plan: Plan, c: Change) -> str:
    label = _label(plan, c.table, c.key)
    if c.kind == "update":
        edits = ", ".join(f"{col}: {_value(plan, c.table, col, c.before[col])} -> {_value(plan, c.table, col, v)}"
                          for col, v in c.values.items())
        return f"~ {c.table} {label}: {edits}"
    return f"{'+' if c.kind == 'insert' else '-'} {c.table} {label}"


def report(plan: Plan, *, everything: bool = False, limit: int = 20) -> Iterator[str]:
    by_table: dict[str, list[Change]] = {}
    for c in plan.changes:
        by_table.setdefault(c.table, []).append(c)
    for table, changes in by_table.items():
        n = Counter(c.kind for c in changes)
        yield f"{table}: {n['insert']} added, {n['update']} changed, {n['delete']} deleted"
        shown = changes if everything else changes[:limit]
        for c in shown:
            yield f"  {_describe(plan, c)}"
        if len(shown) < len(changes):
            yield f"  … {len(changes) - len(shown)} more (--all shows them)"
    if plan.already:
        yield f"{plan.already} edit(s) are already in the database"
    if plan.conflicts:
        yield f"{len(plan.conflicts)} conflict(s):"
        yield from (f"  ! {c}" for c in plan.conflicts)
    elif not plan.changes:
        yield "nothing to apply"
