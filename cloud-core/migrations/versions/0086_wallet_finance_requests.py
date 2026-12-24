"""Financial request queue, private notices and monthly wallet renewal schedule.

Revision ID: 0086
Revises: 0085
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0086"
down_revision: Union[str, None] = "0085"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None
UUID = postgresql.UUID(as_uuid=True)
LEDGER = "'payment_captured', 'refund', 'credit_granted', 'credit_reversed', 'ai_usage_charge', 'manual_adjustment', 'reservation', 'release', 'withdrawal'"


def _ts():
    return [sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
            sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False)]


def upgrade() -> None:
    op.drop_constraint("entry_type", "wallet_ledger_entries", type_="check")
    op.create_check_constraint("entry_type", "wallet_ledger_entries", f"entry_type IN ({LEDGER})")

    op.create_table(
        "wallet_finance_requests",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("wallet_id", UUID, sa.ForeignKey("wallets.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("requested_by_user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), index=True),
        sa.Column("request_type", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending", index=True),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("public_reference", sa.String(40), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("payment_id", UUID, sa.ForeignKey("payments.id", ondelete="SET NULL")),
        sa.Column("reservation_id", UUID, sa.ForeignKey("wallet_reservations.id", ondelete="SET NULL")),
        sa.Column("billing_period", sa.String(7)),
        sa.Column("due_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("external_reference", sa.String(200)),
        sa.Column("customer_note", sa.Text()),
        sa.Column("processed_by_user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("processed_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("processing_note", sa.Text()),
        sa.Column("closed_at", sa.TIMESTAMP(timezone=True)),
        *_ts(),
        sa.CheckConstraint("request_type IN ('top_up', 'withdrawal', 'renewal')", name="request_type"),
        sa.CheckConstraint("status IN ('pending', 'completed', 'rejected', 'cancelled')", name="status"),
        sa.CheckConstraint("amount_cents > 0", name="positive_amount"),
        sa.UniqueConstraint("organization_id", "idempotency_key", name="uq_wallet_finance_request_idempotency"),
        sa.UniqueConstraint("organization_id", "public_reference", name="uq_wallet_finance_request_reference"),
    )
    op.create_index("ix_wallet_finance_request_queue", "wallet_finance_requests",
                    ["organization_id", "status", "created_at"])

    op.create_table(
        "wallet_notifications",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("finance_request_id", UUID, sa.ForeignKey("wallet_finance_requests.id", ondelete="SET NULL"), index=True),
        sa.Column("notification_type", sa.String(40), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("read_at", sa.TIMESTAMP(timezone=True)),
        *_ts(),
        sa.UniqueConstraint("organization_id", "idempotency_key", name="uq_wallet_notification_idempotency"),
    )
    op.create_index("ix_wallet_notification_unread", "wallet_notifications",
                    ["organization_id", "user_id", "read_at"])

    op.create_table(
        "wallet_renewal_plans",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("renewal_day", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("notice_days", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("next_due_at", sa.TIMESTAMP(timezone=True), nullable=False),
        *_ts(),
        sa.CheckConstraint("amount_cents > 0", name="positive_amount"),
        sa.CheckConstraint("renewal_day BETWEEN 1 AND 28", name="renewal_day"),
        sa.CheckConstraint("notice_days BETWEEN 1 AND 30", name="notice_days"),
        sa.UniqueConstraint("organization_id", name="uq_wallet_renewal_plans_organization"),
    )
    op.create_index("ix_wallet_renewal_due", "wallet_renewal_plans", ["enabled", "next_due_at"])


def downgrade() -> None:
    op.drop_index("ix_wallet_renewal_due", table_name="wallet_renewal_plans")
    op.drop_table("wallet_renewal_plans")
    op.drop_index("ix_wallet_notification_unread", table_name="wallet_notifications")
    op.drop_table("wallet_notifications")
    op.drop_index("ix_wallet_finance_request_queue", table_name="wallet_finance_requests")
    op.drop_table("wallet_finance_requests")
    op.drop_constraint("entry_type", "wallet_ledger_entries", type_="check")
    op.create_check_constraint(
        "entry_type", "wallet_ledger_entries",
        "entry_type IN ('payment_captured', 'refund', 'credit_granted', 'credit_reversed', "
        "'ai_usage_charge', 'manual_adjustment', 'reservation', 'release')",
    )
