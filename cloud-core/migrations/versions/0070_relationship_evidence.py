"""Link graph relationships to supporting, opposing, mixed or neutral evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0070"
down_revision = "0069"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "relationship_evidence",
        sa.Column("id", sa.UUID(), primary_key=True, nullable=False),
        sa.Column("organization_id", sa.UUID(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relationship_id", sa.UUID(), sa.ForeignKey("relationships.id", ondelete="CASCADE"), nullable=False),
        sa.Column("evidence_id", sa.UUID(), sa.ForeignKey("evidence.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relation", postgresql.ENUM("supports", "contradicts", "mixed", "neutral", name="evidence_relation", create_type=False), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("relationship_id", "evidence_id", name="uq_relationship_evidence_pair"),
    )
    for column in ("organization_id", "relationship_id", "evidence_id"):
        op.create_index("ix_relationship_evidence_" + column, "relationship_evidence", [column])


def downgrade() -> None:
    op.drop_table("relationship_evidence")
