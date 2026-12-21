"""Engine and session construction."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from recipes import config


def database_url() -> str:
    settings = config.get()
    if not settings.database.url:
        raise RuntimeError(
            f"database.url is not set in {settings.path or 'the config file'}, e.g. "
            "postgresql+psycopg://recipes:recipes@localhost:5432/recipes"
        )
    return settings.database.url


def make_engine(url: str | None = None, **kwargs) -> Engine:
    """An engine for ``url`` (default: ``database.url``), with the pool sized by
    ``database.pool_size`` and ``database.max_overflow`` unless ``kwargs`` say otherwise."""
    if "poolclass" not in kwargs:
        settings = config.get().database
        kwargs.setdefault("pool_size", settings.pool_size)
        kwargs.setdefault("max_overflow", settings.max_overflow)
    return create_engine(url or database_url(), **kwargs)


def make_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=engine or make_engine(), expire_on_commit=False)
