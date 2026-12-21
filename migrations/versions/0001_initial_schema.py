"""Initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)


def _pk() -> sa.Column:
    return sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _archived() -> sa.Column:
    return sa.Column("is_archived", sa.Boolean, nullable=False, server_default=sa.text("false"))


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade() -> None:
    unit_type = postgresql.ENUM(
        "mass", "volume", "count", "length", "temperature", "other", name="unit_type"
    )

    op.create_table(
        "tag_category",
        _pk(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("description", sa.Text),
        sa.UniqueConstraint("name", name="uq_tag_category_name"),
    )

    op.create_table(
        "unit",
        _pk(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("abbreviation", sa.Text, nullable=False),
        sa.Column("unit_type", unit_type, nullable=False),
        sa.UniqueConstraint("name", name="uq_unit_name"),
        sa.UniqueConstraint("abbreviation", name="uq_unit_abbreviation"),
    )

    op.create_table(
        "ingredient",
        _pk(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column(
            "parent_id",
            UUID,
            sa.ForeignKey("ingredient.id", ondelete="RESTRICT", name="fk_ingredient_parent_id"),
        ),
        _archived(),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_ingredient_name_not_empty"),
        sa.CheckConstraint("parent_id <> id", name="ck_ingredient_not_own_parent"),
    )
    op.create_index(
        "uq_ingredient_name_lower", "ingredient", [sa.text("lower(name)")], unique=True
    )
    op.create_index("ix_ingredient_parent_id", "ingredient", ["parent_id"])

    op.create_table(
        "ingredient_alias",
        _pk(),
        sa.Column(
            "ingredient_id",
            UUID,
            sa.ForeignKey(
                "ingredient.id", ondelete="CASCADE", name="fk_ingredient_alias_ingredient_id"
            ),
            nullable=False,
        ),
        sa.Column("alias", sa.Text, nullable=False),
        sa.CheckConstraint("btrim(alias) <> ''", name="ck_ingredient_alias_alias_not_empty"),
    )
    op.create_index(
        "uq_ingredient_alias_alias_lower",
        "ingredient_alias",
        [sa.text("lower(alias)")],
        unique=True,
    )
    op.create_index("ix_ingredient_alias_ingredient_id", "ingredient_alias", ["ingredient_id"])

    op.create_table(
        "tag",
        _pk(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column(
            "category_id",
            UUID,
            sa.ForeignKey("tag_category.id", ondelete="RESTRICT", name="fk_tag_category_id"),
            nullable=False,
        ),
        sa.Column("description", sa.Text),
        sa.Column(
            "parent_id",
            UUID,
            sa.ForeignKey("tag.id", ondelete="RESTRICT", name="fk_tag_parent_id"),
        ),
        _archived(),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_tag_name_not_empty"),
        sa.CheckConstraint("parent_id <> id", name="ck_tag_not_own_parent"),
    )
    op.create_index(
        "uq_tag_category_id_name_lower",
        "tag",
        [sa.text("category_id"), sa.text("lower(name)")],
        unique=True,
    )
    op.create_index("ix_tag_parent_id", "tag", ["parent_id"])

    # recipe <-> recipe_asset and recipe <-> recipe_configuration reference each
    # other, so the cross-table foreign keys are added after all three exist.
    op.create_table(
        "recipe",
        _pk(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("notes", sa.Text),
        sa.Column("preparation_time_seconds", sa.Integer),
        sa.Column("cooking_time_seconds", sa.Integer),
        sa.Column("resting_time_seconds", sa.Integer),
        sa.Column("default_configuration_id", UUID),
        sa.Column("source_id", UUID),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        _archived(),
        sa.Column("rating", sa.SmallInteger),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_recipe_name_not_empty"),
        sa.CheckConstraint(
            "preparation_time_seconds >= 0", name="ck_recipe_preparation_time_non_negative"
        ),
        sa.CheckConstraint(
            "cooking_time_seconds >= 0", name="ck_recipe_cooking_time_non_negative"
        ),
        sa.CheckConstraint(
            "resting_time_seconds >= 0", name="ck_recipe_resting_time_non_negative"
        ),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_recipe_rating_range"),
    )
    op.create_index("ix_recipe_name_lower", "recipe", [sa.text("lower(name)")])
    op.create_index(
        "ix_recipe_active",
        "recipe",
        ["is_archived"],
        postgresql_where=sa.text("NOT is_archived"),
    )
    op.create_index(
        "ix_recipe_default_configuration_id", "recipe", ["default_configuration_id"]
    )

    op.create_table(
        "recipe_configuration",
        _pk(),
        sa.Column(
            "recipe_id",
            UUID,
            sa.ForeignKey(
                "recipe.id", ondelete="CASCADE", name="fk_recipe_configuration_recipe_id"
            ),
            nullable=False,
        ),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("servings", sa.Numeric),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_recipe_configuration_name_not_empty"),
        sa.CheckConstraint("servings > 0", name="ck_recipe_configuration_servings_positive"),
        sa.UniqueConstraint("id", "recipe_id", name="uq_recipe_configuration_id_recipe_id"),
    )
    op.create_index(
        "ix_recipe_configuration_recipe_id", "recipe_configuration", ["recipe_id"]
    )

    op.create_table(
        "recipe_asset",
        _pk(),
        sa.Column(
            "recipe_id",
            UUID,
            sa.ForeignKey("recipe.id", ondelete="SET NULL", name="fk_recipe_asset_recipe_id"),
        ),
        sa.Column("object_key", sa.Text, nullable=False),
        sa.Column("original_filename", sa.Text),
        sa.Column("content_type", sa.Text),
        sa.Column("file_size_bytes", sa.BigInteger),
        sa.Column("checksum", sa.Text),
        sa.Column("source_type", sa.Text),
        sa.Column("description", sa.Text),
        _created_at(),
        sa.UniqueConstraint("object_key", name="uq_recipe_asset_object_key"),
        sa.CheckConstraint(
            "file_size_bytes >= 0", name="ck_recipe_asset_file_size_non_negative"
        ),
    )
    op.create_index("ix_recipe_asset_recipe_id", "recipe_asset", ["recipe_id"])

    op.create_foreign_key(
        "fk_recipe_default_configuration",
        "recipe",
        "recipe_configuration",
        ["default_configuration_id", "id"],
        ["id", "recipe_id"],
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_foreign_key(
        "fk_recipe_source_id",
        "recipe",
        "recipe_asset",
        ["source_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "configuration_ingredient_position",
        _pk(),
        sa.Column(
            "configuration_id",
            UUID,
            sa.ForeignKey(
                "recipe_configuration.id",
                ondelete="CASCADE",
                name="fk_configuration_ingredient_position_configuration_id",
            ),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer, nullable=False),
        sa.Column("notes", sa.Text),
        sa.CheckConstraint(
            "sort_order >= 0",
            name="ck_configuration_ingredient_position_sort_order_non_negative",
        ),
        sa.UniqueConstraint(
            "configuration_id",
            "sort_order",
            name="uq_position_configuration_id_sort_order",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "ix_configuration_ingredient_position_configuration_id",
        "configuration_ingredient_position",
        ["configuration_id"],
    )

    op.create_table(
        "configuration_ingredient_option",
        _pk(),
        sa.Column(
            "position_id",
            UUID,
            sa.ForeignKey(
                "configuration_ingredient_position.id",
                ondelete="CASCADE",
                name="fk_configuration_ingredient_option_position_id",
            ),
            nullable=False,
        ),
        sa.Column(
            "ingredient_id",
            UUID,
            sa.ForeignKey(
                "ingredient.id",
                ondelete="RESTRICT",
                name="fk_configuration_ingredient_option_ingredient_id",
            ),
            nullable=False,
        ),
        sa.Column("preparation", sa.Text),
        sa.Column("quantity", sa.Numeric),
        sa.Column(
            "unit_id",
            UUID,
            sa.ForeignKey(
                "unit.id", ondelete="RESTRICT", name="fk_configuration_ingredient_option_unit_id"
            ),
        ),
        sa.Column("is_default", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("notes", sa.Text),
        sa.CheckConstraint(
            "quantity >= 0", name="ck_configuration_ingredient_option_quantity_non_negative"
        ),
    )
    op.create_index(
        "uq_configuration_ingredient_option_one_default",
        "configuration_ingredient_option",
        ["position_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_index(
        "ix_configuration_ingredient_option_position_id",
        "configuration_ingredient_option",
        ["position_id"],
    )
    op.create_index(
        "ix_configuration_ingredient_option_ingredient_id",
        "configuration_ingredient_option",
        ["ingredient_id"],
    )

    op.create_table(
        "recipe_instruction",
        _pk(),
        sa.Column(
            "recipe_id",
            UUID,
            sa.ForeignKey("recipe.id", ondelete="CASCADE", name="fk_recipe_instruction_recipe_id"),
            nullable=False,
        ),
        sa.Column("sort_order", sa.Integer, nullable=False),
        sa.Column("instruction", sa.Text, nullable=False),
        sa.Column("notes", sa.Text),
        sa.CheckConstraint(
            "sort_order >= 0", name="ck_recipe_instruction_sort_order_non_negative"
        ),
        sa.CheckConstraint(
            "btrim(instruction) <> ''", name="ck_recipe_instruction_instruction_not_empty"
        ),
        sa.UniqueConstraint(
            "recipe_id",
            "sort_order",
            name="uq_recipe_instruction_recipe_id_sort_order",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    op.create_table(
        "recipe_tag",
        sa.Column(
            "recipe_id",
            UUID,
            sa.ForeignKey("recipe.id", ondelete="CASCADE", name="fk_recipe_tag_recipe_id"),
            primary_key=True,
        ),
        sa.Column(
            "tag_id",
            UUID,
            sa.ForeignKey("tag.id", ondelete="CASCADE", name="fk_recipe_tag_tag_id"),
            primary_key=True,
        ),
    )
    op.create_index("ix_recipe_tag_tag_id", "recipe_tag", ["tag_id"])

    # --- Triggers -----------------------------------------------------------

    op.execute(
        """
        CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at := now();
            RETURN NEW;
        END
        $$;

        CREATE TRIGGER recipe_set_updated_at
            BEFORE UPDATE ON recipe
            FOR EACH ROW EXECUTE FUNCTION set_updated_at();
        """
    )

    # Every ingredient position must have exactly one default option. The
    # partial unique index rules out two; this deferred check rules out zero.
    # It runs at commit, so a position and its options can be inserted in any
    # order within one transaction.
    op.execute(
        """
        CREATE FUNCTION check_position_default_option() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            ids uuid[];
            pid uuid;
        BEGIN
            IF TG_TABLE_NAME = 'configuration_ingredient_position' THEN
                ids := ARRAY[NEW.id];
            ELSIF TG_OP = 'INSERT' THEN
                ids := ARRAY[NEW.position_id];
            ELSIF TG_OP = 'DELETE' THEN
                ids := ARRAY[OLD.position_id];
            ELSE
                ids := ARRAY[OLD.position_id, NEW.position_id];
            END IF;

            FOREACH pid IN ARRAY ids LOOP
                -- Skip positions that have since been deleted (e.g. cascades).
                CONTINUE WHEN NOT EXISTS (
                    SELECT 1 FROM configuration_ingredient_position WHERE id = pid
                );
                IF (SELECT count(*) FROM configuration_ingredient_option
                    WHERE position_id = pid AND is_default) <> 1 THEN
                    RAISE EXCEPTION
                        'ingredient position % must have exactly one default option', pid
                        USING ERRCODE = 'check_violation',
                              CONSTRAINT = 'position_has_one_default_option';
                END IF;
            END LOOP;
            RETURN NULL;
        END
        $$;

        CREATE CONSTRAINT TRIGGER position_has_default_option
            AFTER INSERT ON configuration_ingredient_position
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION check_position_default_option();

        CREATE CONSTRAINT TRIGGER option_keeps_position_default
            AFTER INSERT OR UPDATE OR DELETE ON configuration_ingredient_option
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION check_position_default_option();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER option_keeps_position_default ON configuration_ingredient_option")
    op.execute("DROP TRIGGER position_has_default_option ON configuration_ingredient_position")
    op.execute("DROP FUNCTION check_position_default_option()")
    op.execute("DROP TRIGGER recipe_set_updated_at ON recipe")
    op.execute("DROP FUNCTION set_updated_at()")

    op.drop_table("recipe_tag")
    op.drop_table("recipe_instruction")
    op.drop_table("configuration_ingredient_option")
    op.drop_table("configuration_ingredient_position")
    op.drop_constraint("fk_recipe_source_id", "recipe", type_="foreignkey")
    op.drop_constraint("fk_recipe_default_configuration", "recipe", type_="foreignkey")
    op.drop_table("recipe_asset")
    op.drop_table("recipe_configuration")
    op.drop_table("recipe")
    op.drop_table("tag")
    op.drop_table("ingredient_alias")
    op.drop_table("ingredient")
    op.drop_table("unit")
    op.drop_table("tag_category")
    postgresql.ENUM(name="unit_type").drop(op.get_bind())
