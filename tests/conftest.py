"""Test fixtures.

Tests run against a throwaway database created next to the one named by
TEST_DATABASE_URL (or DATABASE_URL): ``<dbname>_test``. It is dropped and
recreated, then migrated to head, once per test session. Each test runs in a
transaction that is rolled back afterwards.
"""

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent


def _base_url():
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        pytest.exit("Set TEST_DATABASE_URL or DATABASE_URL to run the tests", returncode=2)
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


@pytest.fixture(scope="session")
def alembic_config(database_url):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["url"] = database_url
    return cfg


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
