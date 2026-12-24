"""Persist online source searches, ranked results, and provider credentials.

Revision ID: 0097_knowledge_web_search
Revises: 0096_user_owned_wallets
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0097_knowledge_web_search"
down_revision = "0096_user_owned_wallets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_web_search_credentials",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=40), server_default="brave", nullable=False),
        sa.Column("credential_ciphertext", sa.Text(), nullable=False),
        sa.Column("credential_last4", sa.String(length=4), nullable=True),
        sa.Column("configured_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["configured_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", name="uq_knowledge_web_search_credentials_org"),
    )
    op.create_index("ix_knowledge_web_search_credentials_organization_id", "knowledge_web_search_credentials", ["organization_id"])

    op.create_table(
        "knowledge_web_search_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("gap_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("mode", sa.String(length=30), nullable=False),
        sa.Column("provider", sa.String(length=40), server_default="brave", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="queued", nullable=False),
        sa.Column("queries", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("requested_depth", sa.Integer(), server_default="20", nullable=False),
        sa.Column("country", sa.String(length=3), server_default="US", nullable=False),
        sa.Column("search_lang", sa.String(length=12), server_default="en", nullable=False),
        sa.Column("result_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("new_result_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("previously_seen_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("changed_result_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("already_saved_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_kind", sa.String(length=40), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("knowledge_update_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("knowledge_update_status", sa.String(length=24), server_default="not_started", nullable=False),
        sa.Column("knowledge_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_object_id"], ["knowledge_objects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["gap_id"], ["knowledge_gaps.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["knowledge_update_job_id"], ["ai_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["knowledge_version_id"], ["knowledge_versions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", name="uq_knowledge_web_search_runs_id_org"),
        sa.CheckConstraint("status IN ('queued','running','completed','partial','failed')", name="ck_knowledge_web_search_runs_status"),
        sa.CheckConstraint("mode IN ('saved_keywords','manual_update','gap_auto','gap_manual')", name="ck_knowledge_web_search_runs_mode"),
        sa.CheckConstraint("knowledge_update_status IN ('not_started','queued','processing','paused','blocked','completed_version','completed_no_change','failed')", name="ck_knowledge_web_search_runs_update_status"),
        sa.CheckConstraint("requested_depth BETWEEN 1 AND 200", name="ck_knowledge_web_search_runs_depth"),
    )
    op.create_index("ix_knowledge_web_search_runs_organization_id", "knowledge_web_search_runs", ["organization_id"])
    op.create_index("ix_knowledge_web_search_runs_owner_user_id", "knowledge_web_search_runs", ["owner_user_id"])
    op.create_index("ix_knowledge_web_search_runs_knowledge_object_id", "knowledge_web_search_runs", ["knowledge_object_id"])
    op.create_index("ix_knowledge_web_search_runs_gap_id", "knowledge_web_search_runs", ["gap_id"])
    op.create_index("ix_knowledge_web_search_runs_status", "knowledge_web_search_runs", ["status"])
    op.create_index("ix_knowledge_web_search_runs_knowledge_created", "knowledge_web_search_runs", ["organization_id", "knowledge_object_id", "created_at"])
    op.create_index("ix_knowledge_web_search_runs_gap_created", "knowledge_web_search_runs", ["organization_id", "gap_id", "created_at"])
    op.create_index("ix_knowledge_web_search_runs_knowledge_update_job_id", "knowledge_web_search_runs", ["knowledge_update_job_id"])
    op.create_index("ix_knowledge_web_search_runs_knowledge_version_id", "knowledge_web_search_runs", ["knowledge_version_id"])

    op.create_table(
        "knowledge_web_search_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("normalized_url", sa.Text(), nullable=False),
        sa.Column("url_hash", sa.String(length=64), nullable=False),
        sa.Column("domain", sa.String(length=255), nullable=True),
        sa.Column("title", sa.String(length=1000), server_default="", nullable=False),
        sa.Column("snippet", sa.Text(), server_default="", nullable=False),
        sa.Column("page_age", sa.String(length=120), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("matched_queries", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("comparison_state", sa.String(length=20), server_default="new", nullable=False),
        sa.Column("selected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("import_status", sa.String(length=20), server_default="not_imported", nullable=False),
        sa.Column("import_error", sa.Text(), nullable=True),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ingestion_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["run_id", "organization_id"],
            ["knowledge_web_search_runs.id", "knowledge_web_search_runs.organization_id"],
            ondelete="CASCADE",
            name="fk_knowledge_web_search_results_run_org",
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["ingestion_job_id"], ["sync_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", name="uq_knowledge_web_search_results_id_org"),
        sa.UniqueConstraint("run_id", "url_hash", name="uq_knowledge_web_search_results_run_url"),
        sa.CheckConstraint("comparison_state IN ('new','previously_seen','changed','already_saved')", name="ck_knowledge_web_search_results_comparison"),
        sa.CheckConstraint("import_status IN ('not_imported','queued','succeeded','failed','rejected')", name="ck_knowledge_web_search_results_import_status"),
    )
    op.create_index("ix_knowledge_web_search_results_organization_id", "knowledge_web_search_results", ["organization_id"])
    op.create_index("ix_knowledge_web_search_results_run_id", "knowledge_web_search_results", ["run_id"])
    op.create_index("ix_knowledge_web_search_results_source_id", "knowledge_web_search_results", ["source_id"])
    op.create_index("ix_knowledge_web_search_results_ingestion_job_id", "knowledge_web_search_results", ["ingestion_job_id"])
    op.create_index("ix_knowledge_web_search_results_run_position", "knowledge_web_search_results", ["run_id", "position"])
    op.create_index("ix_knowledge_web_search_results_org_hash", "knowledge_web_search_results", ["organization_id", "url_hash"])


def downgrade() -> None:
    op.drop_table("knowledge_web_search_results")
    op.drop_table("knowledge_web_search_runs")
    op.drop_table("knowledge_web_search_credentials")
