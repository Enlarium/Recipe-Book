"""Seed more count units seen in imported recipes

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UNITS = [
    # name, abbreviation, unit_type
    ("jar", "jar", "count"),
    ("bottle", "bottle", "count"),
    ("box", "box", "count"),
    ("bag", "bag", "count"),
    ("envelope", "envelope", "count"),
    ("bunch", "bunch", "count"),
    ("head", "head", "count"),
    ("stalk", "stalk", "count"),
    ("sprig", "sprig", "count"),
    ("stick", "stick", "count"),
    ("strip", "strip", "count"),
    ("sheet", "sheet", "count"),
    ("cube", "cube", "count"),
    ("ear", "ear", "count"),
    ("leaf", "leaf", "count"),
    ("square", "square", "count"),
    ("handful", "handful", "other"),
    ("drop", "drop", "other"),
    ("scoop", "scoop", "other"),
]

unit = sa.table(
    "unit",
    sa.column("name", sa.Text),
    sa.column("abbreviation", sa.Text),
    sa.column("unit_type", postgresql.ENUM(name="unit_type", create_type=False)),
)


def upgrade() -> None:
    op.bulk_insert(
        unit, [{"name": n, "abbreviation": a, "unit_type": t} for n, a, t in UNITS]
    )


def downgrade() -> None:
    op.execute(unit.delete().where(unit.c.name.in_([n for n, _, _ in UNITS])))
