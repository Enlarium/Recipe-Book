from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from recipes.storage.migrate import alembic_config as make_alembic_config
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


def test_time_tag_categories_dropped(make_db):
    eng = make_db("time_tags", "0004")
    with eng.begin() as conn:
        rid = conn.scalar(text("INSERT INTO recipe (name) VALUES ('Quick') RETURNING id"))
        keep = conn.scalar(text(
            "INSERT INTO tag (name, category_id) SELECT 'Summer', id FROM tag_category WHERE name = 'Season' RETURNING id"))
        drop = conn.scalar(text(
            "INSERT INTO tag (name, category_id) SELECT 'Under 30 minutes', id FROM tag_category"
            " WHERE name = 'Preparation time' RETURNING id"))
        conn.execute(text("INSERT INTO recipe_tag (recipe_id, tag_id) VALUES (:r, :a), (:r, :b)"),
                     dict(r=rid, a=keep, b=drop))
        command.upgrade(make_alembic_config(conn), "0005")
    with eng.connect() as conn:
        categories = set(conn.scalars(text("SELECT name FROM tag_category")))
        tags = list(conn.scalars(text("SELECT tag_id FROM recipe_tag")))
    assert not {"Preparation time", "Cooking time"} & categories
    assert tags == [keep]
    with eng.begin() as conn:
        command.downgrade(make_alembic_config(conn), "0004")
        assert {"Preparation time", "Cooking time"} <= set(conn.scalars(text("SELECT name FROM tag_category")))
