"""``recipes``: the admin tool. Settings come from the config file.

    recipes config init [PATH]        write a new config file (asks for the password)
    recipes config check              show the settings in use and test the database
    recipes migrate [REVISION]        upgrade the database schema (default: head)
    recipes import ...                port recipe files (see `recipes import --help`)
    recipes backup create|info|restore|rotate
    recipes thumbnails [--force]      make the small photo copies search results show
    recipes auth hash-password|new-secret

The web server is the separate ``recipes-server`` executable.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from recipes import config

CONFIG_TEMPLATE = """\
# Recipe Book configuration. Relative paths resolve against this file's directory.
# Every key is listed in recipes.example.toml.

[database]
url = "{database_url}"

[storage]
# Original files and attachments (stand-in for object storage).
asset_dir = "assets"

[server]
host = "127.0.0.1"
port = 8000
# Apply database migrations when recipes-server starts.
migrate_on_start = true
# Worker threads for requests: 1 (one at a time) suits a small machine.
threads = 1
# Behind the Cloudflare Worker: the same value as its PROXY_SECRET (docs/deployment/cloudflare.md).
proxy_secret = ''

[auth]
# From `recipes auth hash-password`. Literal (single-quoted) string: it contains '$'.
password_hash = '{password_hash}'
# From `recipes auth new-secret`. Changing it logs out every session.
session_secret = '{session_secret}'
# true: the cookie only travels over HTTPS. Set false for plain http://localhost.
cookie_secure = {cookie_secure}
# true: anyone can view without the password; only editing needs it.
public_view = false

[importer]
workspace_dir = "import"
rules = "import_rules.toml"
model = "claude-opus-5-5"

[backup]
# `recipes backup rotate` writes here and keeps the newest `keep` backups.
dir = "backups"
keep = 50

[anthropic]
# Optional. Empty: use the credentials from `ant auth login`.
api_key = ""
"""

DEFAULT_DATABASE_URL = "postgresql+psycopg://recipes:recipes@localhost:5432/recipes"


def write_new_config(path: Path, *, password_hash: str, database_url: str = DEFAULT_DATABASE_URL,
                     cookie_secure: bool = True) -> None:
    """Write a fresh config file readable only by its owner; refuses to overwrite."""
    from recipes.passwords import new_secret

    text = CONFIG_TEMPLATE.format(
        database_url=database_url,
        password_hash=password_hash,
        session_secret=new_secret(),
        cookie_secure="true" if cookie_secure else "false",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


# --- commands ---------------------------------------------------------------------------


def cmd_config(args) -> int:
    if args.config_command == "init":
        from recipes.passwords import prompt_password_hash

        path = Path(args.path or args.config or config.DEFAULT_FILENAME).expanduser()
        if path.exists():
            print(f"{path} already exists; edit it, or remove it first.", file=sys.stderr)
            return 1
        password_hash = "" if args.no_password else prompt_password_hash()
        if password_hash is None:
            return 1
        write_new_config(path, password_hash=password_hash, database_url=args.database_url,
                         cookie_secure=not args.insecure_cookie)
        print(f"wrote {path} (readable only by you)")
        return 0

    settings = _settings(args)
    print(f"config file: {settings.path}")
    print(json.dumps(config.masked(settings), indent=2))
    from recipes.api.auth import load_config

    problems = []
    if load_config() is None:
        problems.append("auth: password_hash and a session_secret of at least 32 characters are required "
                        "for the web server")
    if not settings.database.url:
        problems.append("database.url is not set")
    else:
        from recipes.storage import make_engine
        from recipes.storage.migrate import current_revision, head_revision

        try:
            engine = make_engine()
            current = current_revision(engine)
            engine.dispose()
        except Exception as exc:
            problems.append(f"database: cannot connect ({type(exc).__name__}: {exc})".splitlines()[0])
        else:
            head = head_revision()
            note = "up to date" if current == head else f"run `recipes migrate` to reach {head}"
            print(f"database: connected, schema revision {current or '(none)'} ({note})")
    for p in problems:
        print(f"problem: {p}", file=sys.stderr)
    return 1 if problems else 0


def cmd_migrate(args) -> int:
    _settings(args)
    from recipes.storage import make_engine
    from recipes.storage.migrate import current_revision, downgrade, upgrade

    engine = make_engine()
    try:
        if args.current:
            print(current_revision(engine) or "(none)")
            return 0
        if args.downgrade:
            downgrade(engine, args.revision)
        else:
            upgrade(engine, args.revision)
        print(f"database schema at {current_revision(engine)}")
    finally:
        engine.dispose()
    return 0


def cmd_import(args) -> int:
    _settings(args)
    from recipes.importer import cli as importer_cli

    return importer_cli.run(args)


def cmd_backup(args) -> int:
    _settings(args)
    from recipes import backup

    return backup.run(args)


def cmd_thumbnails(args) -> int:
    """Make the small copies of stored photos that search results show."""
    _settings(args)
    from sqlalchemy import select

    from recipes.storage import files, make_session_factory
    from recipes.storage.models import RecipeAsset

    made = skipped = failed = 0
    with make_session_factory()() as session:
        rows = session.execute(
            select(RecipeAsset.object_key, RecipeAsset.checksum, RecipeAsset.content_type)
            .where(RecipeAsset.content_type.in_(files.THUMBNAIL_TYPES), RecipeAsset.checksum.is_not(None))
        ).all()
    for key, checksum, _ in rows:
        if not args.force and files.thumbnail_path(checksum) is not None:
            skipped += 1
        elif files.make_thumbnail(key, checksum, force=args.force):
            made += 1
        else:
            failed += 1
            print(f"warning: could not read {key}", file=sys.stderr)
    print(f"thumbnails: {made} made, {skipped} already there, {failed} unreadable")
    return 1 if failed else 0


def cmd_auth(args) -> int:
    from recipes import passwords

    return passwords.run(args)


def _settings(args) -> config.Settings:
    return config.configure(config.load(args.config))


# --- parser -----------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    # Only modules that are cheap to import: every command builds the whole parser.
    # (tests/test_cli.py checks that building it loads no heavy library.)
    from recipes import backup, passwords
    from recipes.importer import arguments as importer_args

    ap = argparse.ArgumentParser(prog="recipes", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", "-c", metavar="PATH",
                    help="config file (default: ./recipes.toml, ~/.config/recipes/recipes.toml, "
                         "/etc/recipes/recipes.toml)")
    sub = ap.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("config", help="create or check the config file")
    p.set_defaults(func=cmd_config)
    csub = p.add_subparsers(dest="config_command", required=True, metavar="COMMAND")
    q = csub.add_parser("init", help="write a new config file with a fresh session secret")
    q.add_argument("path", nargs="?", help="where to write it (default: --config or ./recipes.toml)")
    q.add_argument("--database-url", default=DEFAULT_DATABASE_URL)
    q.add_argument("--insecure-cookie", action="store_true",
                   help="set auth.cookie_secure = false (plain http://localhost)")
    q.add_argument("--no-password", action="store_true",
                   help="leave auth.password_hash empty instead of prompting")
    csub.add_parser("check", help="print the settings in use (secrets hidden) and test the database")

    p = sub.add_parser("migrate", help="upgrade the database schema")
    p.set_defaults(func=cmd_migrate)
    p.add_argument("revision", nargs="?", default="head")
    p.add_argument("--current", action="store_true", help="only print the current revision")
    p.add_argument("--downgrade", action="store_true", help="downgrade to REVISION instead")

    p = sub.add_parser("import", help="port recipe files into the database",
                       description=importer_args.DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.set_defaults(func=cmd_import)
    importer_args.add_arguments(p)

    p = sub.add_parser("backup", help="back up or restore the database and stored files",
                       description=backup.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.set_defaults(func=cmd_backup)
    backup.add_arguments(p)

    p = sub.add_parser("thumbnails", help="make the small photo copies search results show",
                       description="Make a small WebP copy of every stored photo that lacks one. The importer "
                                   "does this for new photos; run it after restoring a backup.")
    p.set_defaults(func=cmd_thumbnails)
    p.add_argument("--force", action="store_true", help="remake existing thumbnails too")

    p = sub.add_parser("auth", help="make a password hash or session secret for the config file")
    p.set_defaults(func=cmd_auth)
    passwords.add_arguments(p.add_subparsers(dest="auth_command", required=True, metavar="COMMAND"))
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except config.ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
