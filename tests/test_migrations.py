from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from recipes.storage.models import Base


def test_models_match_migrations(engine):
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_seed_data(engine):
    with engine.connect() as conn:
        categories = set(conn.scalars(text("SELECT name FROM tag_category")))
        units = conn.scalar(text("SELECT count(*) FROM unit"))
    assert {"Ingredient", "Season", "Equipment", "Rating", "Recipe category"} <= categories
    assert units > 0


def test_downgrade_and_upgrade_round_trip(engine, alembic_config, database_url):
    command.downgrade(alembic_config, "base")
    check = create_engine(database_url)
    try:
        assert inspect(check).get_table_names() == ["alembic_version"]
    finally:
        check.dispose()
    command.upgrade(alembic_config, "head")
    engine.dispose()  # drop pooled connections holding stale type OIDs
