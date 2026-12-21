from alembic import context
from sqlalchemy import create_engine, pool

from recipes.storage.models import Base

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    # Tests (and other callers) may pass a URL explicitly via Config.attributes.
    url = config.attributes.get("url")
    if url:
        return url
    from recipes.storage.db import database_url

    return database_url()  # database.url from the config file


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        _run(connection)


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
