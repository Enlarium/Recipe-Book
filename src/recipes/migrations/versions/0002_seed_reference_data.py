"""Seed tag categories and common units

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TAG_CATEGORIES = [
    ("Ingredient", "Notable ingredients a recipe uses"),
    ("Season", "Seasons or holidays a recipe suits"),
    ("Preparation time", "How long active preparation takes"),
    ("Cooking time", "How long cooking takes"),
    ("Equipment", "Tools a recipe requires, e.g. crockpot"),
    ("Rating", "User rating"),
    ("Recipe category", "Course or dish type, e.g. dessert, soup"),
]

UNITS = [
    # name, abbreviation, unit_type
    ("gram", "g", "mass"),
    ("kilogram", "kg", "mass"),
    ("milligram", "mg", "mass"),
    ("ounce", "oz", "mass"),
    ("pound", "lb", "mass"),
    ("milliliter", "ml", "volume"),
    ("liter", "l", "volume"),
    ("teaspoon", "tsp", "volume"),
    ("tablespoon", "tbsp", "volume"),
    ("cup", "c", "volume"),
    ("fluid ounce", "fl oz", "volume"),
    ("pint", "pt", "volume"),
    ("quart", "qt", "volume"),
    ("gallon", "gal", "volume"),
    ("piece", "pc", "count"),
    ("clove", "clove", "count"),
    ("can", "can", "count"),
    ("package", "pkg", "count"),
    ("slice", "slice", "count"),
    ("inch", "in", "length"),
    ("centimeter", "cm", "length"),
    ("degree Fahrenheit", "°F", "temperature"),
    ("degree Celsius", "°C", "temperature"),
    ("pinch", "pinch", "other"),
    ("dash", "dash", "other"),
]

tag_category = sa.table(
    "tag_category", sa.column("name", sa.Text), sa.column("description", sa.Text)
)
unit = sa.table(
    "unit",
    sa.column("name", sa.Text),
    sa.column("abbreviation", sa.Text),
    sa.column("unit_type", postgresql.ENUM(name="unit_type", create_type=False)),
)


def upgrade() -> None:
    op.bulk_insert(tag_category, [{"name": n, "description": d} for n, d in TAG_CATEGORIES])
    op.bulk_insert(
        unit, [{"name": n, "abbreviation": a, "unit_type": t} for n, a, t in UNITS]
    )


def downgrade() -> None:
    op.execute(
        unit.delete().where(unit.c.name.in_([n for n, _, _ in UNITS]))
    )
    op.execute(
        tag_category.delete().where(
            tag_category.c.name.in_([n for n, _ in TAG_CATEGORIES])
        )
    )
