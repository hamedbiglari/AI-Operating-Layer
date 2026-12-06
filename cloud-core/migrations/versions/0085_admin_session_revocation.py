"""Make administrator sign-out revoke both refresh sessions and issued access tokens.

Revision ID: 0085
Revises: 0084
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0085"
down_revision: Union[str, None] = "0084"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_REASONS = ("logout", "reuse_detected", "expired", "admin_revoked")
_OLD_REASONS = ("logout", "reuse_detected", "expired")


def _constraint(reasons: tuple[str, ...]) -> str:
    allowed = ", ".join(f"'{reason}'" for reason in reasons)
    return (
        "(revoked_at IS NULL AND revoked_reason IS NULL) OR "
        f"(revoked_at IS NOT NULL AND revoked_reason IS NOT NULL AND revoked_reason IN ({allowed}))"
    )


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("auth_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.drop_constraint("ck_auth_sessions_revoked_rows_say_why", "auth_sessions", type_="check")
    op.create_check_constraint("revoked_rows_say_why", "auth_sessions", _constraint(_REASONS))


def downgrade() -> None:
    op.execute("UPDATE auth_sessions SET revoked_reason = 'logout' WHERE revoked_reason = 'admin_revoked'")
    op.drop_constraint("ck_auth_sessions_revoked_rows_say_why", "auth_sessions", type_="check")
    op.create_check_constraint("revoked_rows_say_why", "auth_sessions", _constraint(_OLD_REASONS))
    op.drop_column("users", "auth_version")
