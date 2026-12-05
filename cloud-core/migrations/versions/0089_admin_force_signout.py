"""Revoke every access and refresh token when a platform admin signs a user out.

Revision ID: 0089
Revises: 0088
"""
import sqlalchemy as sa
from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None

_CHECK = "ck_auth_sessions_revoked_rows_say_why"
_OLD = ("logout", "reuse_detected", "expired")
_NEW = _OLD + ("admin_forced",)


def _reason_check(reasons):
    allowed = ", ".join("'" + reason + "'" for reason in reasons)
    return ("(revoked_at IS NULL AND revoked_reason IS NULL) OR "
            "(revoked_at IS NOT NULL AND revoked_reason IS NOT NULL "
            "AND revoked_reason IN (" + allowed + "))")


def upgrade() -> None:
    op.add_column("users", sa.Column("token_generation", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("auth_sessions", sa.Column("token_generation", sa.Integer(), nullable=False, server_default="0"))
    op.drop_constraint(op.f(_CHECK), "auth_sessions", type_="check")
    op.create_check_constraint(op.f(_CHECK), "auth_sessions", _reason_check(_NEW))


def downgrade() -> None:
    # Keep the fact that a session ended even in the older reason vocabulary.
    op.execute("UPDATE auth_sessions SET revoked_reason = 'logout' WHERE revoked_reason = 'admin_forced'")
    op.drop_constraint(op.f(_CHECK), "auth_sessions", type_="check")
    op.create_check_constraint(op.f(_CHECK), "auth_sessions", _reason_check(_OLD))
    op.drop_column("auth_sessions", "token_generation")
    op.drop_column("users", "token_generation")
