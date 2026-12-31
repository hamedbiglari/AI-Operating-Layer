"""Add default-off, per-user permission for online chat research.

Revision ID: 0080
Revises: 0079
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0080"
down_revision: Union[str, None] = "0079"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing users have not granted this permission, so the migration is opt-out by construction.
    op.add_column(
        "user_preferences",
        sa.Column("online_search_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("user_preferences", "online_search_enabled")
