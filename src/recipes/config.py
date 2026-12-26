"""Settings, read from one TOML file.

Every program (``recipes-server``, ``recipes``, the dev scripts) takes its
settings from a config file; nothing reads environment variables. The file is
found by, in order:

1. ``--config PATH`` (passed to :func:`load`),
2. ``./recipes.toml``,
3. ``~/.config/recipes/recipes.toml``,
4. ``/etc/recipes/recipes.toml``.

Relative paths in the file resolve against the file's own directory, so a
program behaves the same whatever directory it is started from. See
``recipes.example.toml`` for every key.

Call :func:`configure` once at startup; :func:`get` returns the active
settings, loading the default file on first use if nothing was configured.
"""

from __future__ import annotations

import contextlib
import dataclasses
import stat
import sys
import threading
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_FILENAME = "recipes.toml"
DEFAULT_MODEL = "claude-opus-5-5"


class ConfigError(Exception):
    """The config file is missing or invalid."""


def search_paths() -> list[Path]:
    return [
        Path.cwd() / DEFAULT_FILENAME,
        Path.home() / ".config" / "recipes" / DEFAULT_FILENAME,
        Path("/etc/recipes") / DEFAULT_FILENAME,
    ]


# --- Settings ---------------------------------------------------------------------------
#
# A field whose type is Path is resolved against the config file's directory.


@dataclass(frozen=True)
class DatabaseSettings:
    url: str = ""
    # Connections the server keeps open, and how many more it may open at a busy moment.
    pool_size: int = 2
    max_overflow: int = 1


@dataclass(frozen=True)
class StorageSettings:
    asset_dir: Path = Path("assets")


@dataclass(frozen=True)
class ServerSettings:
    host: str = "127.0.0.1"
    port: int = 8000
    migrate_on_start: bool = True
    # Worker threads for request handlers and file reads. 1 = one request at a time.
    threads: int = 1
    # Serve the interactive API docs at /docs and /openapi.json.
    api_docs: bool = False
    # Shared with the Cloudflare Worker (its PROXY_SECRET). When set, every request
    # must carry it, and the Worker's client-IP header is trusted. Empty: no check.
    proxy_secret: str = ""


@dataclass(frozen=True)
class AuthSettings:
    password_hash: str = ""
    session_secret: str = ""
    cookie_secure: bool = True
    # Anyone may read without the password; every change still needs a login.
    public_view: bool = False


@dataclass(frozen=True)
class ImporterSettings:
    workspace_dir: Path = Path("import")
    rules: Path = Path("import_rules.toml")
    model: str = DEFAULT_MODEL


@dataclass(frozen=True)
class BackupSettings:
    # Where `recipes backup rotate` writes, and how many of its backups it keeps there.
    dir: Path = Path("backups")
    keep: int = 50


@dataclass(frozen=True)
class AnthropicSettings:
    api_key: str = ""


@dataclass(frozen=True)
class Settings:
    path: Path | None = None
    database: DatabaseSettings = field(default_factory=DatabaseSettings)
    storage: StorageSettings = field(default_factory=StorageSettings)
    server: ServerSettings = field(default_factory=ServerSettings)
    auth: AuthSettings = field(default_factory=AuthSettings)
    importer: ImporterSettings = field(default_factory=ImporterSettings)
    backup: BackupSettings = field(default_factory=BackupSettings)
    anthropic: AnthropicSettings = field(default_factory=AnthropicSettings)


SECTIONS: dict[str, type] = {
    f.name: f.default_factory  # type: ignore[misc]
    for f in dataclasses.fields(Settings)
    if f.name != "path"
}
#: Lowest allowed value of integer keys.
MINIMUMS = {
    ("database", "pool_size"): 1,
    ("database", "max_overflow"): 0,
    ("server", "port"): 1,
    ("server", "threads"): 1,
    ("backup", "keep"): 1,
}
SECRETS = {("server", "proxy_secret"), ("auth", "password_hash"), ("auth", "session_secret"), ("anthropic", "api_key")}


# --- Loading ----------------------------------------------------------------------------


def find(path: str | Path | None = None) -> Path:
    """The config file to use: ``path`` if given, else the first default that exists."""
    if path is not None:
        p = Path(path).expanduser()
        if not p.is_file():
            raise ConfigError(f"Config file not found: {p}")
        return p.resolve()
    candidates = search_paths()
    for p in candidates:
        if p.is_file():
            return p.resolve()
    tried = "\n".join(f"  {p}" for p in candidates)
    raise ConfigError(
        f"No config file found. Pass --config PATH, or create one of:\n{tried}\n"
        "(`recipes config init` writes one; recipes.example.toml lists every key.)"
    )


def _coerce(where: str, kind: type, value: Any, base: Path) -> Any:
    if kind is bool:
        if not isinstance(value, bool):
            raise ConfigError(f"{where} must be true or false, not {value!r}")
        return value
    if kind is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{where} must be an integer, not {value!r}")
        return value
    if not isinstance(value, str):
        raise ConfigError(f"{where} must be a string, not {value!r}")
    if kind is Path:
        if not value.strip():
            raise ConfigError(f"{where} must not be empty")
        return (base / Path(value).expanduser()).resolve()
    return value.strip()


def _field_types(cls: type) -> dict[str, type]:
    # `from __future__ import annotations` makes f.type a string; map it back.
    names = {"str": str, "int": int, "bool": bool, "Path": Path}
    return {f.name: names[f.type] if isinstance(f.type, str) else f.type for f in dataclasses.fields(cls)}


def parse(data: dict[str, Any], *, base: Path, source: str = "config") -> Settings:
    """Settings from already-parsed TOML; relative paths resolve against ``base``."""
    sections: dict[str, Any] = {}
    for name, value in data.items():
        if name not in SECTIONS:
            raise ConfigError(f"{source}: unknown section [{name}] (expected one of: {', '.join(SECTIONS)})")
        if not isinstance(value, dict):
            raise ConfigError(f"{source}: [{name}] must be a table")
    for name, cls in SECTIONS.items():
        values = data.get(name, {})
        types = _field_types(cls)
        kwargs = {}
        for key, value in values.items():
            if key not in types:
                raise ConfigError(f"{source}: unknown key {name}.{key} (expected one of: {', '.join(types)})")
            kwargs[key] = _coerce(f"{source}: {name}.{key}", types[key], value, base)
            low = MINIMUMS.get((name, key))
            if low is not None and kwargs[key] < low:
                raise ConfigError(f"{source}: {name}.{key} must be at least {low}, not {value!r}")
        # Defaults that are relative paths also resolve against the file's directory.
        for f in dataclasses.fields(cls):
            if types[f.name] is Path and f.name not in kwargs:
                kwargs[f.name] = (base / f.default).resolve()
        sections[name] = cls(**kwargs)
    return Settings(**sections)


def _warn_if_readable(path: Path, settings: Settings) -> None:
    has_secret = any(getattr(getattr(settings, s), k) for s, k in SECRETS)
    try:
        mode = path.stat().st_mode
    except OSError:
        return
    if has_secret and mode & (stat.S_IRWXG | stat.S_IRWXO):
        print(
            f"warning: {path} holds secrets but other users can read it; run: chmod 600 {path}",
            file=sys.stderr,
        )


def load(path: str | Path | None = None) -> Settings:
    """Read and validate the config file (see :func:`find` for how it is chosen)."""
    p = find(path)
    try:
        with open(p, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{p}: {exc}") from None
    except OSError as exc:
        raise ConfigError(f"Cannot read {p}: {exc.strerror}") from None
    settings = dataclasses.replace(parse(data, base=p.parent, source=str(p)), path=p)
    _warn_if_readable(p, settings)
    return settings


# --- The active settings ----------------------------------------------------------------

_lock = threading.Lock()
_active: Settings | None = None


def configure(settings: Settings) -> Settings:
    global _active
    with _lock:
        _active = settings
    return settings


def get() -> Settings:
    """The active settings; loads the default config file on first use."""
    global _active
    with _lock:
        if _active is None:
            _active = load()
        return _active


def is_configured() -> bool:
    return _active is not None


@contextlib.contextmanager
def override(base: Settings | None = None, **sections: dict[str, Any] | object) -> Iterator[Settings]:
    """Temporarily replace sections of the active settings (for tests).

    Each keyword names a section and gives either a section object or a dict of
    keys to change in it: ``override(auth={"cookie_secure": False})``.
    """
    global _active
    previous = _active
    current = base or previous or Settings()
    changes = {}
    for name, value in sections.items():
        if name not in SECTIONS:
            raise ConfigError(f"unknown section {name!r}")
        if isinstance(value, dict):
            value = dataclasses.replace(getattr(current, name), **value)
        changes[name] = value
    configure(dataclasses.replace(current, **changes))
    try:
        yield _active  # type: ignore[misc]
    finally:
        with _lock:
            _active = previous


def masked(settings: Settings) -> dict[str, dict[str, Any]]:
    """The settings as plain data with secrets hidden, for ``recipes config check``."""
    out: dict[str, dict[str, Any]] = {}
    for name in SECTIONS:
        section = dataclasses.asdict(getattr(settings, name))
        for key, value in section.items():
            if (name, key) in SECRETS:
                section[key] = "(set)" if value else "(not set)"
            elif name == "database" and key == "url" and value:
                from sqlalchemy.engine import make_url

                section[key] = make_url(value).render_as_string(hide_password=True)
            elif isinstance(value, Path):
                section[key] = str(value)
        out[name] = section
    return out
