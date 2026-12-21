"""Engine and session construction."""

import os

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def database_url() -> str:
    try:
        return os.environ["DATABASE_URL"]
    except KeyError:
        raise RuntimeError(
            "DATABASE_URL is not set, e.g. "
            "postgresql+psycopg://recipes:recipes@localhost:5432/recipes"
        ) from None


def make_engine(url: str | None = None, **kwargs) -> Engine:
    return create_engine(url or database_url(), **kwargs)


def make_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=engine or make_engine(), expire_on_commit=False)
