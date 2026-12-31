"""Synthesis review protocol + PRISMA records (master prompt section 19)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0111_synthesis_protocol"
down_revision = "0110_escalation"
branch_labels = None
depends_on = None

METHODS = "'narrative_review', 'systematic_review', 'umbrella_review', 'meta_analysis', 'other'"


def upgrade() -> None:
    op.create_table(
        "synthesis_review_protocols",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("synthesis_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("method", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=True),
        sa.Column("search_strategy", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("inclusion_criteria", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("exclusion_criteria", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("duplicate_handling", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("screening_decisions", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("retraction_exclusions", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("prisma", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("statistical_method", sa.String(length=200), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_object_id"], ["knowledge_objects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["synthesis_run_id"], ["synthesis_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("method IN (" + METHODS + ")", name="method"),
    )
    op.create_index("ix_synthesis_review_protocols_organization_id", "synthesis_review_protocols", ["organization_id"])
    op.create_index("ix_synthesis_review_protocols_org_ko", "synthesis_review_protocols",
                    ["organization_id", "knowledge_object_id"])


def downgrade() -> None:
    op.drop_index("ix_synthesis_review_protocols_org_ko", table_name="synthesis_review_protocols")
    op.drop_index("ix_synthesis_review_protocols_organization_id", table_name="synthesis_review_protocols")
    op.drop_table("synthesis_review_protocols")
