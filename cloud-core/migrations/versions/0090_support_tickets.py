"""Create direct support tickets and durable message history.

Revision ID: 0090
Revises: 0089
"""
from typing import Sequence, Union
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0090"
down_revision: Union[str, None] = "0089"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table("support_tickets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("category", sa.String(24), server_default="other", nullable=False),
        sa.Column("priority", sa.String(16), server_default="normal", nullable=False),
        sa.Column("status", sa.String(24), server_default="open", nullable=False),
        sa.Column("language", sa.String(2), server_default="en", nullable=False),
        sa.Column("last_message_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("closed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('open','waiting_on_user','waiting_on_admin','closed')", name="ck_support_tickets_status"),
        sa.CheckConstraint("priority IN ('low','normal','high','urgent')", name="ck_support_tickets_priority"),
        sa.CheckConstraint("category IN ('account','billing','knowledge','technical','other')", name="ck_support_tickets_category"),
        sa.CheckConstraint("language IN ('en','fa')", name="ck_support_tickets_language"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id","organization_id"], ["users.id","users.organization_id"],
            name="fk_support_tickets_owner_org", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id","organization_id",name="uq_support_tickets_id_org"))
    op.create_index("ix_support_tickets_organization_id","support_tickets",["organization_id"])
    op.create_index("ix_support_tickets_user_id","support_tickets",["user_id"])
    op.create_index("ix_support_tickets_last_message_at","support_tickets",["last_message_at"])
    op.create_index("ix_support_tickets_queue","support_tickets",["status","priority","last_message_at"])
    op.create_index("ix_support_tickets_owner","support_tickets",["organization_id","user_id","last_message_at"])
    op.create_table("support_ticket_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("author_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("author_kind", sa.String(20), nullable=False),
        sa.Column("source", sa.String(12), server_default="dashboard", nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(32), nullable=True),
        sa.Column("external_message_id", sa.String(255), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("author_kind IN ('user','platform_admin')", name="ck_support_ticket_messages_author_kind"),
        sa.CheckConstraint("source IN ('dashboard','email')", name="ck_support_ticket_messages_source"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ticket_id","organization_id"], ["support_tickets.id","support_tickets.organization_id"],
            name="fk_support_ticket_messages_ticket_org", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"], name="fk_support_ticket_messages_author", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider","external_message_id",name="uq_support_ticket_messages_external"))
    op.create_index("ix_support_ticket_messages_organization_id","support_ticket_messages",["organization_id"])
    op.create_index("ix_support_ticket_messages_ticket_id","support_ticket_messages",["ticket_id"])
    op.create_index("ix_support_ticket_messages_thread","support_ticket_messages",["organization_id","ticket_id","created_at"])


def downgrade() -> None:
    op.drop_table("support_ticket_messages")
    op.drop_table("support_tickets")
