"""Let a recipe choose its display image

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-26

``recipe.image_id`` names the stored image shown for the recipe. Empty means the
automatic choice, as before: the recipe's first file marked as a photo.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("recipe", sa.Column("image_id", postgresql.UUID(as_uuid=True)))
    op.create_foreign_key("fk_recipe_image_id", "recipe", "recipe_asset", ["image_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("fk_recipe_image_id", "recipe", type_="foreignkey")
    op.drop_column("recipe", "image_id")
