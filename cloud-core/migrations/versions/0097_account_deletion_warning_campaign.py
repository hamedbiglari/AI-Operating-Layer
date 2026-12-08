"""Allow the controlled account-deletion warning campaign.

Revision ID: 0097
Revises: 0096_user_owned_wallets
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0097"
down_revision: Union[str, None] = "0096_user_owned_wallets"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("email_campaigns") as batch:
        batch.drop_constraint("ck_email_campaign_key", type_="check")
        batch.create_check_constraint(
            "ck_email_campaign_key",
            "campaign_key IN ('welcome','profile_completion','inactive_90d','account_deletion_warning')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    configured = bind.execute(sa.text(
        "SELECT 1 FROM email_campaigns WHERE campaign_key = 'account_deletion_warning' LIMIT 1"
    )).first()
    queued = bind.execute(sa.text(
        "SELECT 1 FROM email_outbox WHERE campaign_key = 'account_deletion_warning' LIMIT 1"
    )).first()
    if configured or queued:
        raise RuntimeError(
            "Cannot remove the account-deletion warning campaign while its configuration or "
            "delivery history exists; preserve the audit/outbox record and review manually."
        )
    with op.batch_alter_table("email_campaigns") as batch:
        batch.drop_constraint("ck_email_campaign_key", type_="check")
        batch.create_check_constraint(
            "ck_email_campaign_key",
            "campaign_key IN ('welcome','profile_completion','inactive_90d')",
        )
