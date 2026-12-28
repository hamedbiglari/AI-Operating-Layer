"""Semantic internal knowledge links (master prompt section 23)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0112_knowledge_internal_links"
down_revision = "0111_synthesis_protocol"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_internal_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("surface_term", sa.String(length=300), nullable=False),
        sa.Column("matched_alias", sa.String(length=300), nullable=True),
        sa.Column("language", sa.String(length=10), nullable=True),
        sa.Column("match_method", sa.String(length=30), nullable=False, server_default="canonical_name"),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="suggested"),
        sa.Column("proposed_new_page", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("proposed_page_name", sa.String(length=300), nullable=True),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_knowledge_object_id"], ["knowledge_objects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_knowledge_object_id"], ["knowledge_objects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('suggested', 'approved', 'rejected')",
                           name="ck_knowledge_internal_links_status"),
        sa.CheckConstraint("match_method IN ('canonical_name', 'alias', 'multilingual', 'manual')",
                           name="ck_knowledge_internal_links_method"),
        sa.CheckConstraint("status <> 'approved' OR target_knowledge_object_id IS NOT NULL",
                           name="ck_knowledge_internal_links_approved_target"),
    )
    op.create_index("ix_knowledge_internal_links_organization_id", "knowledge_internal_links", ["organization_id"])
    op.create_index("ix_knowledge_internal_links_source", "knowledge_internal_links",
                    ["organization_id", "source_knowledge_object_id"])
    op.create_index("ix_knowledge_internal_links_target", "knowledge_internal_links",
                    ["organization_id", "target_knowledge_object_id"])
    op.create_index("ix_knowledge_internal_links_source_knowledge_object_id", "knowledge_internal_links",
                    ["source_knowledge_object_id"])
    op.create_index("ix_knowledge_internal_links_target_knowledge_object_id", "knowledge_internal_links",
                    ["target_knowledge_object_id"])


def downgrade() -> None:
    op.drop_index("ix_knowledge_internal_links_target_knowledge_object_id", table_name="knowledge_internal_links")
    op.drop_index("ix_knowledge_internal_links_source_knowledge_object_id", table_name="knowledge_internal_links")
    op.drop_index("ix_knowledge_internal_links_target", table_name="knowledge_internal_links")
    op.drop_index("ix_knowledge_internal_links_source", table_name="knowledge_internal_links")
    op.drop_index("ix_knowledge_internal_links_organization_id", table_name="knowledge_internal_links")
    op.drop_table("knowledge_internal_links")