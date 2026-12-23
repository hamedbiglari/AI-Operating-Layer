"""Track source fingerprints on Knowledge extraction items.

Revision ID: 0089
Revises: 0088
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0089"
down_revision: Union[str, None] = "0088"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ai_job_items", sa.Column("input_fingerprint", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_ai_job_items_document_fingerprint", "ai_job_items",
        ["organization_id", "document_id", "input_fingerprint"],
    )


def downgrade() -> None:
    op.drop_index("ix_ai_job_items_document_fingerprint", table_name="ai_job_items")
    op.drop_column("ai_job_items", "input_fingerprint")
