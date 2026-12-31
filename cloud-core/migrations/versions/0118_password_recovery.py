"""One-use password recovery and accurate session revocation reason.

Revision ID: 0118_password_recovery
Revises: 0117_account_deletion_warning
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "0118_password_recovery"
down_revision = "0117_account_deletion_warning"
branch_labels = None
depends_on = None

_CHECK = "ck_auth_sessions_revoked_rows_say_why"


def _reason_check(reasons):
    allowed = ", ".join("'" + reason + "'" for reason in reasons)
    return ("(revoked_at IS NULL AND revoked_reason IS NULL) OR "
            "(revoked_at IS NOT NULL AND revoked_reason IS NOT NULL "
            "AND revoked_reason IN (" + allowed + "))")


def upgrade() -> None:
    op.create_table(
        "password_reset_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("issued_by_admin_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"],
                                ondelete="CASCADE", name="fk_password_reset_requests_user_org"),
        sa.ForeignKeyConstraint(["issued_by_admin_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("token_hash", name="uq_password_reset_requests_token_hash"),
    )
    op.create_index("ix_password_reset_requests_user_id", "password_reset_requests", ["user_id"])
    op.drop_constraint(op.f(_CHECK), "auth_sessions", type_="check")
    op.create_check_constraint(op.f(_CHECK), "auth_sessions", _reason_check(
        ("logout", "reuse_detected", "expired", "admin_revoked", "password_reset")))


def downgrade() -> None:
    op.execute("UPDATE auth_sessions SET revoked_reason = 'logout' WHERE revoked_reason = 'password_reset'")
    op.drop_constraint(op.f(_CHECK), "auth_sessions", type_="check")
    op.create_check_constraint(op.f(_CHECK), "auth_sessions", _reason_check(
        ("logout", "reuse_detected", "expired", "admin_revoked")))
    op.drop_index("ix_password_reset_requests_user_id", table_name="password_reset_requests")
    op.drop_table("password_reset_requests")
