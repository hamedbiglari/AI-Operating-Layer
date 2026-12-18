"""Persist Claim origin for future graph projection synchronization."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


relationship_origin = postgresql.ENUM(
    "extracted", "inferred", "user_asserted", "system_derived", "human_verified", "imported",
    name="relationship_origin", create_type=False,
)


def upgrade() -> None:
    op.add_column(
        "claims",
        sa.Column("relationship_origin", relationship_origin, nullable=True),
    )
    op.execute("UPDATE claims SET relationship_origin = 'user_asserted' WHERE source_generated IS FALSE")


def downgrade() -> None:
    op.drop_column("claims", "relationship_origin")
