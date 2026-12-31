"""Track durable email delivery attempts for wallet notices.

Revision ID: 0087
Revises: 0086
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0087"
down_revision: Union[str, None] = "0086"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "wallet_notifications",
        sa.Column("email_attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column("wallet_notifications", sa.Column("email_last_attempt_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("wallet_notifications", sa.Column("email_sent_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("wallet_notifications", sa.Column("email_error", sa.String(length=500), nullable=True))
    op.create_index(
        "ix_wallet_notification_email_pending",
        "wallet_notifications",
        ["email_sent_at", "email_last_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_wallet_notification_email_pending", table_name="wallet_notifications")
    op.drop_column("wallet_notifications", "email_error")
    op.drop_column("wallet_notifications", "email_sent_at")
    op.drop_column("wallet_notifications", "email_last_attempt_at")
    op.drop_column("wallet_notifications", "email_attempts")
