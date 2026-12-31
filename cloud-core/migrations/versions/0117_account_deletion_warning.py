"""Allow a disabled-by-default account deletion warning campaign.

Revision ID: 0117_account_deletion_warning
Revises: 0116_source_registration_method
"""

import sqlalchemy as sa
from alembic import op

revision = "0117_account_deletion_warning"
down_revision = "0116_source_registration_method"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_email_campaign_key", "email_campaigns", type_="check")
    op.create_check_constraint(
        "ck_email_campaign_key", "email_campaigns",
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
        raise RuntimeError("Preserve account-deletion warning configuration and outbox history before downgrade.")
    op.drop_constraint("ck_email_campaign_key", "email_campaigns", type_="check")
    op.create_check_constraint(
        "ck_email_campaign_key", "email_campaigns",
        "campaign_key IN ('welcome','profile_completion','inactive_90d')",
    )
