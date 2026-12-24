"""Add explicit tenant ownership to shared configuration and support delivery rows.

Revision ID: 0098_tenant_scope_remaining_tables
Revises: 0097_knowledge_web_search
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0098_tenant_scope"
down_revision = "0097_knowledge_web_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("coupons", sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_coupons_organization_id", "coupons", "organizations",
                          ["organization_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_coupons_organization_id", "coupons", ["organization_id"])

    op.add_column("email_campaigns", sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_email_campaigns_organization_id", "email_campaigns", "organizations",
                          ["organization_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_email_campaigns_organization_id", "email_campaigns", ["organization_id"])

    op.create_unique_constraint("uq_support_ticket_messages_id_org", "support_ticket_messages",
                                ["id", "organization_id"])
    op.add_column("support_channel_outbox", sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.execute(sa.text(
        "UPDATE support_channel_outbox AS o "
        "SET organization_id = m.organization_id "
        "FROM support_ticket_messages AS m "
        "WHERE m.id = o.message_id"
    ))
    op.alter_column("support_channel_outbox", "organization_id", nullable=False)
    op.create_foreign_key("fk_support_channel_outbox_organization_id", "support_channel_outbox", "organizations",
                          ["organization_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_support_channel_outbox_message_org", "support_channel_outbox",
                          "support_ticket_messages", ["message_id", "organization_id"],
                          ["id", "organization_id"], ondelete="CASCADE")
    op.create_foreign_key("fk_support_channel_outbox_link_org", "support_channel_outbox",
                          "support_channel_links", ["link_id", "organization_id"],
                          ["id", "organization_id"], ondelete="CASCADE")
    op.create_index("ix_support_channel_outbox_organization_id", "support_channel_outbox", ["organization_id"])


def downgrade() -> None:
    op.drop_index("ix_support_channel_outbox_organization_id", table_name="support_channel_outbox")
    op.drop_constraint("fk_support_channel_outbox_link_org", "support_channel_outbox", type_="foreignkey")
    op.drop_constraint("fk_support_channel_outbox_message_org", "support_channel_outbox", type_="foreignkey")
    op.drop_constraint("fk_support_channel_outbox_organization_id", "support_channel_outbox", type_="foreignkey")
    op.drop_column("support_channel_outbox", "organization_id")
    op.drop_constraint("uq_support_ticket_messages_id_org", "support_ticket_messages", type_="unique")

    op.drop_index("ix_email_campaigns_organization_id", table_name="email_campaigns")
    op.drop_constraint("fk_email_campaigns_organization_id", "email_campaigns", type_="foreignkey")
    op.drop_column("email_campaigns", "organization_id")
    op.drop_index("ix_coupons_organization_id", table_name="coupons")
    op.drop_constraint("fk_coupons_organization_id", "coupons", type_="foreignkey")
    op.drop_column("coupons", "organization_id")
