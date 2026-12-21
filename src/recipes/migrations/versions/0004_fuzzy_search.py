"""Enable fuzzystrmatch and unaccent for typo- and accent-tolerant name search

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-20

``fuzzystrmatch`` and ``unaccent`` ship with PostgreSQL (contrib) and are
trusted extensions, so the database owner can enable them without being a
superuser.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS fuzzystrmatch")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS unaccent")
    op.execute("DROP EXTENSION IF EXISTS fuzzystrmatch")
