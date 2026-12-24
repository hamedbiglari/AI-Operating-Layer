"""Persist component-level completeness audit attempts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0105_knowledge_component_audits"
down_revision = "0104_refresh_provider_budget"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_component_audits",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("package_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_key", sa.String(length=200), nullable=False),
        sa.Column("audit_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_element_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_chunk_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("knowledge_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("component_key", sa.String(length=300), nullable=False),
        sa.Column("component_kind", sa.String(length=32), nullable=False),
        sa.Column("component_text", sa.Text(), nullable=False),
        sa.Column("component_hash", sa.String(length=64), nullable=False),
        sa.Column("snapshot_hash", sa.String(length=64), nullable=True),
        sa.Column("input_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("disposition", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("exact_spans", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("claim_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("evidence_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("section_keys", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("model_name", sa.String(length=200), nullable=True),
        sa.Column("prompt_version", sa.String(length=80), nullable=False),
        sa.Column("processing_outcome", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("review_reason", sa.Text(), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.CheckConstraint(
            "disposition IN ('pending','represented','duplicate','contradictory','irrelevant','uncertain','extraction_failed','analysis_incomplete')",
            name="ck_knowledge_component_audits_disposition",
        ),
        sa.CheckConstraint("attempt BETWEEN 1 AND 3", name="ck_knowledge_component_audits_attempt_bounded"),
        sa.CheckConstraint(
            "disposition <> 'irrelevant' OR (review_reason IS NOT NULL AND reviewed_by_user_id IS NOT NULL)",
            name="ck_knowledge_component_audits_irrelevant_needs_review_reason",
        ),
        sa.CheckConstraint("component_hash ~ '^[0-9a-f]{64}$'", name="ck_knowledge_component_audits_component_hash_sha256"),
        sa.CheckConstraint(
            "input_fingerprint IS NULL OR input_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_knowledge_component_audits_input_fingerprint_sha256",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["knowledge_object_id", "organization_id"],
            ["knowledge_objects.id", "knowledge_objects.organization_id"],
            name="fk_knowledge_component_audits_ko_scope", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["package_id", "organization_id", "knowledge_object_id"],
            ["knowledge_transfer_packages.id", "knowledge_transfer_packages.organization_id",
             "knowledge_transfer_packages.knowledge_object_id"],
            name="fk_knowledge_component_audits_package_scope", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["document_element_id"], ["document_elements.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["document_chunk_id"], ["document_chunks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["knowledge_version_id"], ["knowledge_versions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "knowledge_object_id", "item_key", "component_key", "component_hash", "attempt",
            name="uq_knowledge_component_audit_attempt",
        ),
        sa.UniqueConstraint("package_id", "component_key", "component_hash",
                            name="uq_knowledge_component_audit_package_component"),
    )
    op.create_index("ix_knowledge_component_audits_organization_id", "knowledge_component_audits", ["organization_id"])
    op.create_index("ix_knowledge_component_audits_knowledge_object_id", "knowledge_component_audits", ["knowledge_object_id"])
    op.create_index("ix_knowledge_component_audits_package_id", "knowledge_component_audits", ["package_id"])
    op.create_index(
        "ix_knowledge_component_audits_latest", "knowledge_component_audits",
        ["organization_id", "knowledge_object_id", "item_key", "component_key", "created_at"],
    )
    op.create_index(
        "ix_knowledge_component_audits_package", "knowledge_component_audits",
        ["organization_id", "package_id", "disposition"],
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_component_audits_package", table_name="knowledge_component_audits")
    op.drop_index("ix_knowledge_component_audits_latest", table_name="knowledge_component_audits")
    op.drop_index("ix_knowledge_component_audits_package_id", table_name="knowledge_component_audits")
    op.drop_index("ix_knowledge_component_audits_knowledge_object_id", table_name="knowledge_component_audits")
    op.drop_index("ix_knowledge_component_audits_organization_id", table_name="knowledge_component_audits")
    op.drop_table("knowledge_component_audits")
