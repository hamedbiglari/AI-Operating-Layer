"""Durable incremental knowledge refresh and one synthesis per source snapshot.

Revision ID: 0092
Revises: 0091
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_refreshes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("policy_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("manifest_hash", sa.String(64), nullable=False),
        sa.Column("source_manifest", postgresql.JSONB(), nullable=False),
        sa.Column("new_document_ids", postgresql.JSONB(), nullable=False),
        sa.Column("extraction_job_keys", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_object_id", "organization_id"],
                                ["knowledge_objects.id", "knowledge_objects.organization_id"],
                                ondelete="CASCADE", name="fk_knowledge_refreshes_topic_org"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("knowledge_object_id", "manifest_hash", name="uq_knowledge_refreshes_manifest"),
    )
    for column in ("organization_id", "knowledge_object_id", "owner_user_id", "status"):
        op.create_index("ix_knowledge_refreshes_" + column, "knowledge_refreshes", [column])
    op.add_column("synthesis_runs", sa.Column("knowledge_refresh_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_synthesis_runs_knowledge_refresh", "synthesis_runs", "knowledge_refreshes",
                          ["knowledge_refresh_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint("uq_synthesis_runs_knowledge_refresh", "synthesis_runs", ["knowledge_refresh_id"])


def downgrade() -> None:
    op.drop_constraint("uq_synthesis_runs_knowledge_refresh", "synthesis_runs", type_="unique")
    op.drop_constraint("fk_synthesis_runs_knowledge_refresh", "synthesis_runs", type_="foreignkey")
    op.drop_column("synthesis_runs", "knowledge_refresh_id")
    for column in ("status", "owner_user_id", "knowledge_object_id", "organization_id"):
        op.drop_index("ix_knowledge_refreshes_" + column, table_name="knowledge_refreshes")
    op.drop_table("knowledge_refreshes")
