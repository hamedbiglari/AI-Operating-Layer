"""Add private support-ticket message attachments.

Revision ID: 0093_support_ticket_attachments
Revises: 0092_support_channels
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0093_support_ticket_attachments"
down_revision: Union[str, None] = "0092_support_channels"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_support_ticket_messages_id_ticket_org",
        "support_ticket_messages",
        ["id", "ticket_id", "organization_id"],
    )
    op.create_table(
        "support_ticket_attachments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("uploaded_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=255), server_default="application/octet-stream", nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "byte_size BETWEEN 1 AND 5242880",
            name="ck_support_ticket_attachments_size",
        ),
        sa.CheckConstraint(
            "(message_id IS NULL AND expires_at IS NOT NULL) OR (message_id IS NOT NULL AND expires_at IS NULL)",
            name="ck_support_ticket_attachments_pending_state",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id", "organization_id"],
            ["support_tickets.id", "support_tickets.organization_id"],
            ondelete="CASCADE",
            name="fk_support_ticket_attachments_ticket_org",
        ),
        sa.ForeignKeyConstraint(
            ["message_id", "ticket_id", "organization_id"],
            ["support_ticket_messages.id", "support_ticket_messages.ticket_id", "support_ticket_messages.organization_id"],
            ondelete="CASCADE",
            name="fk_support_ticket_attachments_message_ticket_org",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by_user_id"], ["users.id"], ondelete="SET NULL",
            name="fk_support_ticket_attachments_uploader",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_support_ticket_attachments_ticket",
        "support_ticket_attachments",
        ["organization_id", "ticket_id", "created_at"],
    )
    op.create_index(
        "ix_support_ticket_attachments_message",
        "support_ticket_attachments",
        ["message_id", "created_at"],
    )
    op.create_index(
        "ix_support_ticket_attachments_expiry",
        "support_ticket_attachments",
        ["expires_at"],
        postgresql_where=sa.text("message_id IS NULL"),
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM support_ticket_attachments) THEN
                RAISE EXCEPTION 'Unsafe downgrade: support ticket attachments exist';
            END IF;
        END;
        $$;
    """)
    op.drop_index("ix_support_ticket_attachments_expiry", table_name="support_ticket_attachments")
    op.drop_index("ix_support_ticket_attachments_message", table_name="support_ticket_attachments")
    op.drop_index("ix_support_ticket_attachments_ticket", table_name="support_ticket_attachments")
    op.drop_table("support_ticket_attachments")
    op.drop_constraint(
        "uq_support_ticket_messages_id_ticket_org",
        "support_ticket_messages",
        type_="unique",
    )
