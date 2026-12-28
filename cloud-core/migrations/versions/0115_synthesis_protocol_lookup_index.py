"""Add the synthesis protocol knowledge-object lookup index.

Revision ID: 0115_synthesis_lookup_index
Revises: 0114_merge_publication
"""

from alembic import op

revision = "0115_synthesis_lookup_index"
down_revision = "0114_merge_publication"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_synthesis_review_protocols_knowledge_object_id",
        "synthesis_review_protocols", ["knowledge_object_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_synthesis_review_protocols_knowledge_object_id",
        table_name="synthesis_review_protocols",
    )
