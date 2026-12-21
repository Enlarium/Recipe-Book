"""Test fixtures.

Tests run against a throwaway database created next to the one named by
``database.url`` in the config file (./recipes.toml, or the file named by the
test-only TEST_RECIPES_CONFIG; TEST_DATABASE_URL overrides the URL itself):
``<dbname>_test``. It is dropped and
recreated, then migrated to head, once per test session. Each test runs in a
transaction that is rolled back afterwards.
"""

import dataclasses
import os
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from recipes import config
from recipes.storage.migrate import alembic_config as make_alembic_config

ROOT = Path(__file__).resolve().parent.parent


def _base_url():
    # Test-only overrides; the application itself never reads the environment.
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        try:
            url = config.load(os.environ.get("TEST_RECIPES_CONFIG")).database.url
        except config.ConfigError as exc:
            pytest.exit(f"{exc}\n(or set TEST_DATABASE_URL)", returncode=2)
    if not url:
        pytest.exit("database.url is not set in the config file (or set TEST_DATABASE_URL)", returncode=2)
    return make_url(url)


@pytest.fixture(scope="session")
def database_url():
    base = _base_url()
    test_url = base.set(database=f"{base.database}_test")
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{test_url.database}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{test_url.database}"'))
    admin.dispose()
    yield test_url.render_as_string(hide_password=False)


@pytest.fixture
def make_db(database_url):
    """Create empty databases next to the test database; drop them afterwards."""
    base = make_url(database_url)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    engines = []

    def make(suffix, revision=None):
        name = f"{base.database}_{suffix}"
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        eng = create_engine(base.set(database=name))
        engines.append((name, eng))
        if revision:
            with eng.begin() as conn:
                command.upgrade(make_alembic_config(conn), revision)
        return eng

    yield make
    for name, eng in engines:
        eng.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="session")
def alembic_config(database_url):
    return make_alembic_config(url=database_url)


@pytest.fixture(scope="session")
def engine(database_url, alembic_config):
    command.upgrade(alembic_config, "head")
    eng = create_engine(database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    with engine.connect() as conn:
        trans = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        trans.rollback()


TEST_PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="session")
def password_hash():
    from recipes.api.auth import hash_password

    # Cheap scrypt parameters keep the tests fast; production uses the defaults.
    return hash_password(TEST_PASSWORD, n=2**4)


@pytest.fixture(autouse=True)
def test_settings(database_url, tmp_path_factory):
    """Every test runs with its own settings: the test database, a scratch asset
    and import directory, no auth. ``set_config`` changes them for one test."""
    scratch = tmp_path_factory.mktemp("settings")
    base = config.Settings(
        database=config.DatabaseSettings(url=database_url),
        storage=config.StorageSettings(asset_dir=scratch / "assets"),
        importer=config.ImporterSettings(workspace_dir=scratch / "import", rules=ROOT / "import_rules.toml"),
    )
    with config.override(base) as settings:
        yield settings


@pytest.fixture
def set_config():
    """``set_config(auth={"cookie_secure": True})``: change sections of the active
    settings for the rest of the test (``test_settings`` restores them)."""

    def apply(**sections):
        current = config.get()
        changes = {
            name: dataclasses.replace(getattr(current, name), **value) if isinstance(value, dict) else value
            for name, value in sections.items()
        }
        return config.configure(dataclasses.replace(current, **changes))

    return apply


@pytest.fixture
def auth_env(monkeypatch, password_hash, set_config):
    from recipes.api import auth

    set_config(auth={"password_hash": password_hash, "session_secret": "s" * 48, "cookie_secure": False})
    monkeypatch.setattr(auth, "FAILURE_DELAY_SECONDS", 0)
    monkeypatch.setattr(auth, "limiter", auth.FailureLimiter())
    return auth
