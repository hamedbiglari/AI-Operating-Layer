"""Retain administrator-deleted audit logs until their purge deadline."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "archived_audit_logs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("archived_by", sa.UUID(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("purge_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
    )
    op.create_index("ix_archived_audit_logs_purge_at", "archived_audit_logs", ["purge_at"])


def downgrade() -> None:
    op.execute("LOCK TABLE archived_audit_logs IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM archived_audit_logs)")):
        raise RuntimeError("Cannot drop the audit archive while retained records exist.")
    op.drop_table("archived_audit_logs")
