"""Merge the publication operations and CI processing histories.

Revision ID: 0114_merge_publication
Revises: 0107_original_source_publish_ops, 0113_knowledge_gap_details
"""

from collections.abc import Sequence

revision: str = "0114_merge_publication"
down_revision: tuple[str, str] = (
    "0107_original_source_publish_ops",
    "0113_knowledge_gap_details",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
