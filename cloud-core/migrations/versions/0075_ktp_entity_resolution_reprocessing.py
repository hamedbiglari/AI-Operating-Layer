"""Link an immutable KTP retry to the source package and confirmed match decisions."""

import sqlalchemy as sa
from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_transfer_packages",
        sa.Column("reprocessed_from_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_knowledge_transfer_packages_reprocessed_from_scope",
        "knowledge_transfer_packages",
        "knowledge_transfer_packages",
        ["reprocessed_from_id", "organization_id", "knowledge_object_id"],
        ["id", "organization_id", "knowledge_object_id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_knowledge_transfer_packages_reprocessed_from",
        "knowledge_transfer_packages",
        ["reprocessed_from_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_transfer_packages_reprocessed_from", table_name="knowledge_transfer_packages")
    op.drop_constraint(
        "fk_knowledge_transfer_packages_reprocessed_from_scope",
        "knowledge_transfer_packages",
        type_="foreignkey",
    )
    op.drop_column("knowledge_transfer_packages", "reprocessed_from_id")
