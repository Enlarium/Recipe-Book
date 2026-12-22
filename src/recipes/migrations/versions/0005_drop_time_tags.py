"""Drop the Preparation time and Cooking time tag categories

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-21

Recipes keep their times as minutes (preparation_time_seconds,
cooking_time_seconds); tags like "Under 30 minutes" only repeated them.
Deleting a tag removes its recipe links (ON DELETE CASCADE). The downgrade
brings back the two empty categories, not the tags.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CATEGORIES = [
    ("Preparation time", "How long active preparation takes"),
    ("Cooking time", "How long cooking takes"),
]

_IDS = "SELECT id FROM tag_category WHERE name IN ('Preparation time', 'Cooking time')"


def upgrade() -> None:
    # Tags elsewhere whose parent is one of these (none expected) lose the parent.
    op.execute(f"UPDATE tag SET parent_id = NULL WHERE parent_id IN (SELECT id FROM tag WHERE category_id IN ({_IDS}))")
    op.execute(f"DELETE FROM tag WHERE category_id IN ({_IDS})")
    op.execute(f"DELETE FROM tag_category WHERE id IN ({_IDS})")


def downgrade() -> None:
    tag_category = sa.table("tag_category", sa.column("name", sa.Text), sa.column("description", sa.Text))
    op.bulk_insert(tag_category, [{"name": n, "description": d} for n, d in CATEGORIES])
