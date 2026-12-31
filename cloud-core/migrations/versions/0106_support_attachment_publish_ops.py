"""Add durable transactional support-attachment publication markers.

Revision ID: 0106_attachment_publish_ops
Revises: 0105_knowledge_component_audits
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0106_attachment_publish_ops"
down_revision = "0105_knowledge_component_audits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_attachment_publish_ops",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attachment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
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
            name="ck_support_attachment_publish_ops_state",
        ),
        sa.CheckConstraint(
            "byte_size BETWEEN 1 AND 5242880",
            name="ck_support_attachment_publish_ops_size",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_support_attachment_publish_ops_target",
        "support_attachment_publish_ops",
        ["organization_id", "attachment_id"],
    )
    op.create_index(
        "ix_support_attachment_publish_ops_created",
        "support_attachment_publish_ops",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_support_attachment_publish_ops_created",
        table_name="support_attachment_publish_ops",
    )
    op.drop_index(
        "ix_support_attachment_publish_ops_target",
        table_name="support_attachment_publish_ops",
    )
    op.drop_table("support_attachment_publish_ops")