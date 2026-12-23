"""Bound web sign-in to one hour unless the user explicitly remembers this browser.

Revision ID: 0084
Revises: 0083
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0084"
down_revision: Union[str, None] = "0083"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing rows cannot be classified safely by user-agent. The first valid browser/native
    # refresh will classify them; browser refresh also enforces the original one-hour deadline.
    op.add_column(
        "auth_sessions",
        sa.Column("session_kind", sa.String(length=16), nullable=False, server_default=sa.text("'legacy'")),
    )
    op.add_column(
        "auth_sessions",
        sa.Column("keep_signed_in", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "auth_sessions",
        sa.Column("persistence_decided_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "session_kind_is_known", "auth_sessions", "session_kind IN ('legacy', 'browser', 'native')",
    )
    op.create_check_constraint(
        "remember_only_browser", "auth_sessions", "keep_signed_in = false OR session_kind = 'browser'",
    )
    op.create_check_constraint(
        "remember_choice_is_recorded", "auth_sessions",
        "keep_signed_in = false OR persistence_decided_at IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("remember_choice_is_recorded", "auth_sessions", type_="check")
    op.drop_constraint("remember_only_browser", "auth_sessions", type_="check")
    op.drop_constraint("session_kind_is_known", "auth_sessions", type_="check")
    op.drop_column("auth_sessions", "persistence_decided_at")
    op.drop_column("auth_sessions", "keep_signed_in")
    op.drop_column("auth_sessions", "session_kind")
