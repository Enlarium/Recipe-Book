"""``recipes-server``: the web interface and JSON API in one process.

    recipes-server [--config PATH]

Reads the config file (see :mod:`recipes.config`), applies database migrations
if ``server.migrate_on_start`` is set, then serves on ``server.host``:``server.port``.

The server is built for small machines: migrations run in a short-lived child
process, so Alembic never stays loaded in the server, and request handlers run
on ``server.threads`` worker threads (one by default).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback
from collections.abc import Callable

from recipes import config

log = logging.getLogger("recipes.server")


#: glibc mallopt() parameters (malloc.h).
_M_MMAP_THRESHOLD = -3
_M_ARENA_MAX = -8


def tune_malloc() -> bool:
    """Make glibc give large blocks back to the system as soon as they are freed.

    By default glibc raises its mmap threshold each time a large block is freed,
    so the next one comes from the heap and stays there: one login (scrypt takes
    16 MB) or one big response then keeps the server 15-30 MB bigger for good.
    A fixed threshold of 128 KB stops that, and two arenas are plenty for the
    few threads the server runs. Does nothing (returns False) without glibc.
    """
    import ctypes
    import ctypes.util

    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
        mallopt = libc.mallopt
    except (OSError, AttributeError):
        return False
    mallopt.argtypes = [ctypes.c_int, ctypes.c_int]
    return bool(mallopt(_M_MMAP_THRESHOLD, 128 * 1024)) and bool(mallopt(_M_ARENA_MAX, 2))


def prepare(settings: config.Settings) -> None:
    """Everything before serving: activate the settings, check auth, migrate."""
    config.configure(settings)
    from recipes.api.auth import load_config

    if load_config() is None:
        log.warning(
            "auth.password_hash and auth.session_secret are not both set in %s: "
            "every API route will answer 503 until they are",
            settings.path,
        )
    check_asset_dir(settings)
    if settings.server.migrate_on_start:
        in_child_process(migrate)


def check_asset_dir(settings: config.Settings) -> bool:
    """Log where stored files are served from; warn if the server can't read them.

    The config is read once, at startup, so a server started before
    ``storage.asset_dir`` was set (or before the files were copied there) keeps
    answering 404 for every file. Returns whether the folder looks usable.
    """
    folder = settings.storage.asset_dir
    log.info("asset_dir: %s", folder)
    if not folder.is_dir():
        log.warning(
            "storage.asset_dir %s does not exist: every stored file will answer 404 "
            "(expected on a new install before the first import). Set it in %s, "
            "or copy the files there, then restart the server",
            folder, settings.path,
        )
        return False
    if not os.access(folder, os.R_OK | os.X_OK):
        log.warning("storage.asset_dir %s is not readable by this user: every stored file "
                    "will answer 404", folder)
        return False
    return True


def migrate() -> None:
    from recipes.storage import make_engine
    from recipes.storage.migrate import current_revision, upgrade

    from sqlalchemy.pool import NullPool

    engine = make_engine(poolclass=NullPool)
    try:
        upgrade(engine)
        log.info("database schema at %s", current_revision(engine))
    finally:
        engine.dispose()


def in_child_process(fn: Callable[[], None]) -> None:
    """Run ``fn`` in a forked child and wait for it, so the memory it takes
    (Alembic's modules, for migrations) goes back to the system when it ends.

    An exception in the child is raised here as :class:`ChildFailed`, with the
    child's exception type and message.
    """
    read_end, write_end = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:  # the child: never return into the caller's code
        os.close(read_end)
        status = 0
        try:
            fn()
        except BaseException as exc:  # noqa: BLE001 (everything is reported to the parent)
            status = 1
            log.debug("%s", traceback.format_exc())
            os.write(write_end, f"{type(exc).__name__}: {exc}".encode(errors="replace"))
        finally:
            os.close(write_end)
            logging.shutdown()
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(status)
    os.close(write_end)
    with os.fdopen(read_end, "rb") as pipe:
        message = pipe.read().decode(errors="replace")
    _, status = os.waitpid(pid, 0)
    if os.waitstatus_to_exitcode(status) != 0:
        raise ChildFailed(message or f"child process ended with status {os.waitstatus_to_exitcode(status)}")


class ChildFailed(Exception):
    """:func:`in_child_process` failed; the message is the child's ``Type: message``."""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="recipes-server", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", "-c", metavar="PATH",
                    help="config file (default: ./recipes.toml, ~/.config/recipes/recipes.toml, "
                         "/etc/recipes/recipes.toml)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(message)s")
    logging.getLogger("alembic").setLevel(logging.WARNING)  # its plugin setup chatter
    tune_malloc()
    try:
        settings = config.load(args.config)
        prepare(settings)
    except (config.ConfigError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ChildFailed as exc:  # e.g. database unreachable during migration
        print(f"error: startup failed: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: startup failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    import uvicorn

    from recipes.api.app import app

    log.info("config file: %s", settings.path)
    uvicorn.run(app, host=settings.server.host, port=settings.server.port, log_config=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
