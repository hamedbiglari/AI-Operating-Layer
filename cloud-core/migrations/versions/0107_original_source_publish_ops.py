"""Add durable transactional original-source publication markers.

Revision ID: 0107_original_source_publish_ops
Revises: 0106_attachment_publish_ops
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0107_original_source_publish_ops"
down_revision = "0106_attachment_publish_ops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "original_source_publish_ops",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_hash", sa.String(length=64), nullable=False),
        sa.Column("suffix", sa.String(length=16), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            sa.String(length=16),
            server_default="pending",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('pending','conflict')",
            name="ck_original_source_publish_ops_state",
        ),
        sa.CheckConstraint(
            "byte_size BETWEEN 1 AND 268435456",
            name="ck_original_source_publish_ops_size",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_original_source_publish_ops_target",
        "original_source_publish_ops",
        ["organization_id", "owner_user_id", "source_hash"],
    )
    op.create_index(
        "ix_original_source_publish_ops_created",
        "original_source_publish_ops",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_original_source_publish_ops_created",
        table_name="original_source_publish_ops",
    )
    op.drop_index(
        "ix_original_source_publish_ops_target",
        table_name="original_source_publish_ops",
    )
    op.drop_table("original_source_publish_ops")