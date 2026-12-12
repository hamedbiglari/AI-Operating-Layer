"""Add external support-channel links, secure pairing tokens and delivery outbox.

Revision ID: 0092_support_channels
Revises: 0091
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0092_support_channels"
down_revision: Union[str, None] = "0091"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "support_channel_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("external_chat_id", sa.String(length=200), nullable=False),
        sa.Column("external_user_id", sa.String(length=200), nullable=True),
        sa.Column("display_name", sa.String(length=120), nullable=True),
        sa.Column("linked_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("last_inbound_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_outbound_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("channel IN ('telegram','whatsapp')", name="ck_support_channel_links_channel"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["user_id", "organization_id"], ["users.id", "users.organization_id"],
            ondelete="CASCADE", name="fk_support_channel_links_owner_org",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", name="uq_support_channel_links_id_org"),
    )
    op.create_index("ix_support_channel_links_organization_id", "support_channel_links", ["organization_id"])
    op.create_index("ix_support_channel_links_user_id", "support_channel_links", ["user_id"])
    op.create_index(
        "uq_support_channel_links_active_external", "support_channel_links",
        ["channel", "external_chat_id"], unique=True, postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "uq_support_channel_links_active_owner", "support_channel_links",
        ["organization_id", "user_id", "channel"], unique=True, postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_support_channel_links_owner", "support_channel_links",
        ["organization_id", "user_id", "channel"], unique=False,
    )

    op.create_table(
        "support_channel_link_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("channel IN ('telegram','whatsapp')", name="ck_support_channel_link_tokens_channel"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["user_id", "organization_id"], ["users.id", "users.organization_id"],
            ondelete="CASCADE", name="fk_support_channel_link_tokens_owner_org",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_support_channel_link_tokens_hash"),
    )
    op.create_index(
        "ix_support_channel_link_tokens_expiry", "support_channel_link_tokens",
        ["channel", "expires_at", "consumed_at"],
    )
    op.create_index(
        "ix_support_channel_link_tokens_owner", "support_channel_link_tokens",
        ["organization_id", "user_id", "channel"],
    )

    op.create_table(
        "support_channel_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("link_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("locked_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sent_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("provider_message_ids", sa.JSON(), server_default=sa.text("'[]'::json"), nullable=False),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("provider IN ('telegram','whatsapp')", name="ck_support_channel_outbox_provider"),
        sa.CheckConstraint("status IN ('pending','sending','sent','failed','blocked')", name="ck_support_channel_outbox_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_support_channel_outbox_attempts"),
        sa.ForeignKeyConstraint(["message_id"], ["support_ticket_messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["link_id"], ["support_channel_links.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_id", name="uq_support_channel_outbox_message"),
    )
    op.create_index(
        "ix_support_channel_outbox_due", "support_channel_outbox",
        ["status", "next_attempt_at", "locked_until"],
    )
    op.create_index("ix_support_channel_outbox_link", "support_channel_outbox", ["link_id", "created_at"])

    op.add_column("support_tickets", sa.Column("channel_provider", sa.String(length=24), nullable=True))
    op.create_check_constraint(
        "ck_support_tickets_channel_provider", "support_tickets",
        "channel_provider IS NULL OR channel_provider IN ('telegram','whatsapp')",
    )
    op.add_column(
        "support_tickets",
        sa.Column("channel_link_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_support_tickets_channel_link", "support_tickets", "support_channel_links",
        ["channel_link_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_support_tickets_channel_link_id", "support_tickets", ["channel_link_id"])

    op.drop_constraint("ck_support_ticket_messages_source", "support_ticket_messages", type_="check")
    op.create_check_constraint(
        "ck_support_ticket_messages_source", "support_ticket_messages",
        "source IN ('dashboard','email','telegram','whatsapp')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_support_ticket_messages_source", "support_ticket_messages", type_="check")
    op.create_check_constraint(
        "ck_support_ticket_messages_source", "support_ticket_messages",
        "source IN ('dashboard','email')",
    )
    op.drop_index("ix_support_tickets_channel_link_id", table_name="support_tickets")
    op.drop_constraint("fk_support_tickets_channel_link", "support_tickets", type_="foreignkey")
    op.drop_column("support_tickets", "channel_link_id")
    op.drop_constraint("ck_support_tickets_channel_provider", "support_tickets", type_="check")
    op.drop_column("support_tickets", "channel_provider")
    op.drop_index("ix_support_channel_outbox_link", table_name="support_channel_outbox")
    op.drop_index("ix_support_channel_outbox_due", table_name="support_channel_outbox")
    op.drop_table("support_channel_outbox")
    op.drop_index("ix_support_channel_link_tokens_owner", table_name="support_channel_link_tokens")
    op.drop_index("ix_support_channel_link_tokens_expiry", table_name="support_channel_link_tokens")
    op.drop_table("support_channel_link_tokens")
    op.drop_index("ix_support_channel_links_owner", table_name="support_channel_links")
    op.drop_index("uq_support_channel_links_active_owner", table_name="support_channel_links")
    op.drop_index("uq_support_channel_links_active_external", table_name="support_channel_links")
    op.drop_index("ix_support_channel_links_user_id", table_name="support_channel_links")
    op.drop_index("ix_support_channel_links_organization_id", table_name="support_channel_links")
    op.drop_table("support_channel_links")
