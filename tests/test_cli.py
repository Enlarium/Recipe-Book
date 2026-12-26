import tomllib

import pytest
from sqlalchemy import create_engine

from recipes import cli, config, server
from recipes.api.auth import verify_password
from recipes.storage.migrate import current_revision, head_revision


def test_help(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for command in ["config", "migrate", "import", "backup", "thumbnails", "auth"]:
        assert command in out


def test_import_and_backup_subcommands_parse():
    args = cli.build_parser().parse_args(["import", "review", "list", "--status", "review"])
    assert (args.import_command, args.action, args.status) == ("review", "list", ["review"])
    args = cli.build_parser().parse_args(["-c", "x.toml", "backup", "restore", "b.zip", "--replace"])
    assert (args.config, args.backup_command, args.replace) == ("x.toml", "restore", True)
    args = cli.build_parser().parse_args(["backup", "create", "b.zip", "--database-only"])
    assert (args.path, args.database_only, args.allow_missing_files) == ("b.zip", True, False)


def test_database_only_backup_rejects_allow_missing_files(capsys):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["backup", "create", "--database-only", "--allow-missing-files"])
    assert "not allowed with" in capsys.readouterr().err


def test_config_init(tmp_path, monkeypatch):
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "pw")
    path = tmp_path / "sub" / "recipes.toml"
    assert cli.main(["config", "init", str(path), "--database-url", "postgresql+psycopg://a@b/c"]) == 0
    assert path.stat().st_mode & 0o777 == 0o600
    data = tomllib.loads(path.read_text())
    assert data["database"]["url"] == "postgresql+psycopg://a@b/c"
    assert verify_password("pw", data["auth"]["password_hash"])
    assert len(data["auth"]["session_secret"]) >= 32
    s = config.load(path)
    assert s.auth.cookie_secure is True and s.storage.asset_dir == path.parent / "assets"
    assert cli.main(["config", "init", str(path)]) == 1  # never overwrites


def test_missing_config_is_reported(tmp_path, capsys):
    assert cli.main(["--config", str(tmp_path / "nope.toml"), "migrate", "--current"]) == 2
    assert "not found" in capsys.readouterr().err


def _config_file(tmp_path, url):
    path = tmp_path / "recipes.toml"
    path.write_text(f'[database]\nurl = "{url}"\n[server]\nport = 8123\n')
    return path


@pytest.fixture
def fresh_db(make_db):
    return make_db("cli_migrate").url.render_as_string(hide_password=False)


def test_migrate(tmp_path, fresh_db, capsys):
    path = _config_file(tmp_path, fresh_db)
    assert cli.main(["-c", str(path), "migrate", "0001"]) == 0
    assert cli.main(["-c", str(path), "migrate", "--current"]) == 0
    assert capsys.readouterr().out.strip().endswith("0001")
    assert cli.main(["-c", str(path), "migrate"]) == 0
    engine = create_engine(fresh_db)
    assert current_revision(engine) == head_revision()
    engine.dispose()


def test_config_check(tmp_path, fresh_db, capsys):
    path = _config_file(tmp_path, fresh_db)
    assert cli.main(["-c", str(path), "config", "check"]) == 1  # auth missing
    captured = capsys.readouterr()
    assert "database: connected" in captured.out and "auth:" in captured.err


def test_server_migrates_then_serves(tmp_path, fresh_db, monkeypatch):
    calls = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: calls.update(app=app, **kw))
    path = _config_file(tmp_path, fresh_db)
    assert server.main(["--config", str(path)]) == 0
    from recipes.api.app import app

    assert calls == {"app": app, "host": "127.0.0.1", "port": 8123, "log_config": None}
    engine = create_engine(fresh_db)
    assert current_revision(engine) == head_revision()
    engine.dispose()


def test_server_reports_unreachable_database(tmp_path, capsys):
    path = _config_file(tmp_path, "postgresql+psycopg://x:y@127.0.0.1:1/none")
    assert server.main(["--config", str(path)]) == 1
    assert "startup failed" in capsys.readouterr().err


_touched = []


def test_in_child_process_keeps_the_parent_clean():
    server.in_child_process(lambda: _touched.append("child"))
    assert _touched == []  # the child's memory went away with it

    def fail():
        raise ValueError("no database")

    with pytest.raises(server.ChildFailed, match="ValueError: no database"):
        server.in_child_process(fail)


def test_thumbnails_command(tmp_path, fresh_db, capsys):
    from PIL import Image

    from recipes.storage import make_session_factory, repository

    path = tmp_path / "recipes.toml"
    path.write_text(f'[database]\nurl = "{fresh_db}"\n[storage]\nasset_dir = "assets"\n')
    assert cli.main(["-c", str(path), "migrate"]) == 0
    (tmp_path / "assets" / "originals").mkdir(parents=True)
    Image.new("RGB", (800, 400), "green").save(tmp_path / "assets" / "originals" / "p.png")
    (tmp_path / "assets" / "originals" / "bad.jpg").write_bytes(b"nope")
    with make_session_factory()() as s:
        repository.register_asset(s, "originals/p.png", content_type="image/png", checksum="aa")
        repository.register_asset(s, "originals/bad.jpg", content_type="image/jpeg", checksum="bb")
        repository.register_asset(s, "originals/x.pdf", content_type="application/pdf", checksum="cc")
        s.commit()
    capsys.readouterr()
    assert cli.main(["-c", str(path), "thumbnails"]) == 1  # one unreadable
    assert "1 made, 0 already there, 1 unreadable" in capsys.readouterr().out
    assert (tmp_path / "assets" / "thumbnails" / "aa.webp").is_file()
    assert cli.main(["-c", str(path), "thumbnails"]) == 1
    assert "0 made, 1 already there, 1 unreadable" in capsys.readouterr().out


def test_tune_malloc():
    import platform

    # glibc: a fixed mmap threshold, so freed large blocks go back to the system.
    assert server.tune_malloc() is (platform.libc_ver()[0] == "glibc")


# --- what each command loads -----------------------------------------------------------
# `recipes` builds its whole parser for every command, and the timer runs
# `recipes backup rotate` twice a day on a 1/8-core machine. These run in a fresh
# interpreter: this one has everything loaded already.

HEAVY = ("sqlalchemy", "alembic", "psycopg", "fastapi", "starlette", "pydantic",
         "openpyxl", "docx", "PIL", "anthropic")


def _loaded_after(code: str, *argv: str) -> set[str]:
    import subprocess
    import sys

    probe = f"""
import sys
{code}
print(" ".join(sorted({{m.split(".")[0] for m in sys.modules}} & set({HEAVY!r}))))
"""
    out = subprocess.run([sys.executable, "-c", probe, *argv], capture_output=True, text=True, check=True).stdout
    return set(out.split())


def test_parser_and_auth_commands_load_nothing_heavy():
    assert _loaded_after(
        "from recipes import cli, passwords\n"
        "cli.build_parser().parse_args(['backup', 'rotate'])\n"
        "passwords.new_secret(); passwords.hash_password('x', n=2**4)"
    ) == set()


def test_backup_rotate_loads_only_the_database_libraries(tmp_path, make_db):
    """Creating a backup needs SQLAlchemy and psycopg, not Alembic, FastAPI or the importer."""
    url = make_db("cli_rotate", "head").url.render_as_string(hide_password=False)
    loaded = _loaded_after(
        "from recipes import backup\n"
        "from sqlalchemy import create_engine\n"
        "from pathlib import Path\n"
        "backup.rotate(create_engine(sys.argv[1]), Path(sys.argv[2]), keep=2)",
        url, str(tmp_path / "backups"),
    )
    assert loaded == {"sqlalchemy", "psycopg"}
    assert len(list((tmp_path / "backups").glob("recipes-backup-*.zip"))) == 1
