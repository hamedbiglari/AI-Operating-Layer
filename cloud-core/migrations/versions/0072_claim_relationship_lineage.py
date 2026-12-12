"""Link graph relationships to their source Claims."""

import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "relationships",
        sa.Column("source_claim_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_relationships_source_claim_id_claims",
        "relationships",
        "claims",
        ["source_claim_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_relationships_source_claim_id",
        "relationships",
        ["source_claim_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_relationships_source_claim_id", "relationships", type_="unique")
    op.drop_constraint("fk_relationships_source_claim_id_claims", "relationships", type_="foreignkey")
    op.drop_column("relationships", "source_claim_id")
