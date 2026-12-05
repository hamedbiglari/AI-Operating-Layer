"""Persist private support threads and messages.

Revision ID: 0090
Revises: 0089
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_threads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("last_message_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("request_id", sa.String(80), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "organization_id"], ["users.id", "users.organization_id"],
            ondelete="CASCADE", name="fk_support_threads_owner_org",
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_support_threads_id_organization_id"),
        sa.UniqueConstraint("owner_user_id", "request_id", name="uq_support_threads_owner_request"),
        sa.CheckConstraint("status IN ('open', 'closed')", name=op.f("ck_support_threads_status")),
    )
    op.create_index("ix_support_threads_owner_activity", "support_threads",
                    ["organization_id", "owner_user_id", "last_message_at"])
    op.create_index("ix_support_threads_admin_activity", "support_threads", ["status", "last_message_at"])
    op.create_table(
        "support_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("thread_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("author_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("author_kind", sa.String(20), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("request_id", sa.String(80), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["thread_id", "organization_id"], ["support_threads.id", "support_threads.organization_id"],
            ondelete="CASCADE", name="fk_support_messages_thread_org",
        ),
        sa.UniqueConstraint("thread_id", "request_id", name="uq_support_messages_thread_request"),
        sa.CheckConstraint("author_kind IN ('user', 'platform_admin')", name=op.f("ck_support_messages_author_kind")),
        sa.CheckConstraint("char_length(body) BETWEEN 1 AND 10000", name=op.f("ck_support_messages_body_length")),
    )
    op.create_index("ix_support_messages_thread_created", "support_messages", ["thread_id", "created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_support_messages_thread_created", table_name="support_messages")
    op.drop_table("support_messages")
    op.drop_index("ix_support_threads_admin_activity", table_name="support_threads")
    op.drop_index("ix_support_threads_owner_activity", table_name="support_threads")
    op.drop_table("support_threads")
