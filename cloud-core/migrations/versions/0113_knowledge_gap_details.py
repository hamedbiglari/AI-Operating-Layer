"""Knowledge gap reason/evidence/resolution history (master prompt section 23)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0113_knowledge_gap_details"
down_revision = "0112_knowledge_internal_links"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("knowledge_gaps", sa.Column("reason", sa.Text(), nullable=True))
    op.add_column("knowledge_gaps", sa.Column("existing_evidence", sa.Text(), nullable=True))
    op.add_column("knowledge_gaps", sa.Column("missing_evidence", sa.Text(), nullable=True))
    op.add_column("knowledge_gaps", sa.Column("suggested_resolution", sa.Text(), nullable=True))
    op.add_column("knowledge_gaps", sa.Column(
        "resolution_history", postgresql.JSONB(astext_type=sa.Text()),
        server_default="[]", nullable=False,
    ))
    op.add_column("knowledge_gaps", sa.Column(
        "metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True,
    ))


def downgrade() -> None:
    op.drop_column("knowledge_gaps", "metadata")
    op.drop_column("knowledge_gaps", "resolution_history")
    op.drop_column("knowledge_gaps", "suggested_resolution")
    op.drop_column("knowledge_gaps", "missing_evidence")
    op.drop_column("knowledge_gaps", "existing_evidence")
    op.drop_column("knowledge_gaps", "reason")