import re
from pathlib import Path

import pytest

from recipes import config

SRC = Path(__file__).resolve().parent.parent / "src" / "recipes"


def write(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text)
    path.chmod(mode)
    return path


def test_defaults_and_relative_paths(tmp_path):
    p = write(tmp_path / "recipes.toml", '[database]\nurl = "postgresql+psycopg://u@h/db"\n'
                                         '[storage]\nasset_dir = "data/assets"\n')
    s = config.load(p)
    assert s.path == p.resolve()
    assert s.database.url == "postgresql+psycopg://u@h/db"
    assert s.storage.asset_dir == tmp_path / "data" / "assets"
    # Defaults that are paths also resolve next to the file, not the CWD.
    assert s.importer.workspace_dir == tmp_path / "import"
    assert s.importer.rules == tmp_path / "import_rules.toml"
    assert s.importer.model == config.DEFAULT_MODEL
    assert (s.server.host, s.server.port, s.server.migrate_on_start) == ("127.0.0.1", 8000, True)
    # Sized for a small machine: one request at a time, a tiny connection pool, no API docs.
    assert (s.server.threads, s.server.api_docs) == (1, False)
    assert (s.database.pool_size, s.database.max_overflow) == (2, 1)
    assert s.auth.cookie_secure is True and s.auth.password_hash == "" and s.anthropic.api_key == ""


def test_absolute_paths_kept(tmp_path):
    p = write(tmp_path / "c.toml", f'[storage]\nasset_dir = "{tmp_path / "elsewhere"}"\n')
    assert config.load(p).storage.asset_dir == tmp_path / "elsewhere"


@pytest.mark.parametrize(
    "text, message",
    [
        ("[databse]\nurl = 'x'\n", "unknown section [databse]"),
        ("[server]\nprot = 1\n", "unknown key server.prot"),
        ("[server]\nport = '8000'\n", "server.port must be an integer"),
        ("[server]\nport = true\n", "server.port must be an integer"),
        ("[auth]\ncookie_secure = 0\n", "auth.cookie_secure must be true or false"),
        ("[database]\nurl = 5\n", "database.url must be a string"),
        ("[storage]\nasset_dir = ''\n", "storage.asset_dir must not be empty"),
        ("server = 1\n", "[server] must be a table"),
        ("[server]\nthreads = 0\n", "server.threads must be at least 1"),
        ("[database]\npool_size = 0\n", "database.pool_size must be at least 1"),
        ("[database]\nmax_overflow = -1\n", "database.max_overflow must be at least 0"),
        ("[server\n", "c.toml"),
    ],
)
def test_invalid(tmp_path, text, message):
    p = write(tmp_path / "c.toml", text)
    with pytest.raises(config.ConfigError) as exc:
        config.load(p)
    assert message in str(exc.value)
    assert str(p) in str(exc.value)


def test_explicit_path_must_exist(tmp_path):
    with pytest.raises(config.ConfigError, match="not found"):
        config.load(tmp_path / "missing.toml")


def test_lookup_order(tmp_path, monkeypatch):
    a, b, c = (tmp_path / n for n in "abc")
    for d in (a, b, c):
        d.mkdir()
    monkeypatch.setattr(config, "search_paths", lambda: [a / "recipes.toml", b / "recipes.toml", c / "recipes.toml"])
    with pytest.raises(config.ConfigError) as exc:
        config.find()
    for d in (a, b, c):
        assert str(d / "recipes.toml") in str(exc.value)
    write(c / "recipes.toml", "")
    assert config.find() == c / "recipes.toml"
    write(b / "recipes.toml", "")
    assert config.find() == b / "recipes.toml"
    assert config.find(c / "recipes.toml") == c / "recipes.toml"


def test_warns_when_secrets_are_readable(tmp_path, capsys):
    p = write(tmp_path / "c.toml", "[auth]\nsession_secret = 'x'\n", mode=0o644)
    config.load(p)
    assert "chmod 600" in capsys.readouterr().err
    p.chmod(0o600)
    config.load(p)
    assert capsys.readouterr().err == ""
    write(tmp_path / "plain.toml", "[server]\nport = 1\n", mode=0o644)
    config.load(tmp_path / "plain.toml")
    assert capsys.readouterr().err == ""  # nothing secret in it


def test_override_restores():
    before = config.get()
    with config.override(server={"port": 1234}) as s:
        assert config.get() is s and s.server.port == 1234
        assert s.database == before.database
    assert config.get() is before


def test_masked_hides_secrets():
    s = config.Settings(
        database=config.DatabaseSettings(url="postgresql+psycopg://u:hunter2@h/db"),
        auth=config.AuthSettings(password_hash="scrypt$...", session_secret=""),
        anthropic=config.AnthropicSettings(api_key="sk-ant-xyz"),
    )
    out = config.masked(s)
    assert "hunter2" not in str(out) and "sk-ant-xyz" not in str(out) and "scrypt" not in str(out)
    assert out["auth"]["password_hash"] == "(set)" and out["auth"]["session_secret"] == "(not set)"


def test_example_config_is_valid():
    s = config.load(SRC.parent.parent / "recipes.example.toml")
    assert s.database.url


def test_application_reads_no_environment_variables():
    offenders = [
        f"{path.relative_to(SRC)}:{n}"
        for path in SRC.rglob("*.py")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"os\.environ|getenv|os\.putenv", line)
    ]
    assert offenders == []


def test_engine_pool_comes_from_settings():
    from sqlalchemy.pool import NullPool

    from recipes.storage import make_engine

    with config.override(database={"url": "postgresql+psycopg://u@h/db", "pool_size": 3, "max_overflow": 0}):
        engine = make_engine()
        assert (engine.pool.size(), engine.pool._max_overflow) == (3, 0)  # noqa: SLF001
        assert isinstance(make_engine(poolclass=NullPool).pool, NullPool)
