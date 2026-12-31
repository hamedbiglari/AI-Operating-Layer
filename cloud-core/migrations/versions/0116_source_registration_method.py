"""Record how newly registered sources entered the inventory."""

import sqlalchemy as sa
from alembic import op

revision = "0116_source_registration_method"
down_revision = "0115_synthesis_lookup_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing rows may lack reliable provenance. Leave those methods unknown.
    op.add_column("sources", sa.Column("registration_method", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("sources", "registration_method")
