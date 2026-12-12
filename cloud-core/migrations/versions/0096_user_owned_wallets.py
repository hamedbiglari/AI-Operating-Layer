"""Migrate organization wallets to user-owned wallets without reallocating balances.

Revision ID: 0096_user_owned_wallets
Revises: 0095_support_dialogue
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0096_user_owned_wallets"
down_revision = "0095_support_dialogue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "wallets",
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_wallets_owner_user_id", "wallets", ["owner_user_id"], unique=False)
    op.create_foreign_key(
        "fk_wallets_owner_user_org", "wallets", "users",
        ["owner_user_id", "organization_id"], ["id", "organization_id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint("uq_wallets_organization", "wallets", type_="unique")
    op.create_unique_constraint("uq_wallets_org_owner", "wallets", ["organization_id", "owner_user_id"])
    op.drop_constraint("uq_wallet_renewal_plans_organization", "wallet_renewal_plans", type_="unique")
    op.create_unique_constraint(
        "uq_wallet_renewal_plans_org_user", "wallet_renewal_plans", ["organization_id", "user_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    duplicate_org = bind.execute(sa.text(
        "SELECT organization_id FROM wallets GROUP BY organization_id HAVING count(*) > 1 LIMIT 1"
    )).first()
    if duplicate_org is not None:
        raise RuntimeError(
            "Cannot downgrade user-owned wallets while an organization has multiple wallets; "
            "preserve balances and use an explicit reconciliation migration."
        )
    op.drop_constraint("uq_wallet_renewal_plans_org_user", "wallet_renewal_plans", type_="unique")
    op.create_unique_constraint("uq_wallet_renewal_plans_organization", "wallet_renewal_plans", ["organization_id"])
    op.drop_constraint("uq_wallets_org_owner", "wallets", type_="unique")
    op.create_unique_constraint("uq_wallets_organization", "wallets", ["organization_id"])
    op.drop_constraint("fk_wallets_owner_user_org", "wallets", type_="foreignkey")
    op.drop_index("ix_wallets_owner_user_id", table_name="wallets")
    op.drop_column("wallets", "owner_user_id")
