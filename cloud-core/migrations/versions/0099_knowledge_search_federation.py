"""Persist federated source-search progress and prior result snapshots.

Revision ID: 0099_knowledge_search_federation
Revises: 0098_knowledge_web_search_expansion
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0099_knowledge_search_federation"
down_revision = "0098_knowledge_web_search_expansion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("knowledge_web_search_runs", "provider",
                    existing_type=sa.String(length=40), server_default="federated")
    op.add_column("knowledge_web_search_runs", sa.Column(
        "processed_query_count", sa.Integer(), server_default="0", nullable=False))
    op.add_column("knowledge_web_search_runs", sa.Column("effective_depth", sa.Integer(), nullable=True))
    op.add_column("knowledge_web_search_runs", sa.Column(
        "provider_statuses", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column("knowledge_web_search_runs", sa.Column(
        "expansion_completed", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_check_constraint("ck_knowledge_web_search_runs_effective_depth",
        "knowledge_web_search_runs", "effective_depth IS NULL OR effective_depth BETWEEN 1 AND 200")
    op.add_column("knowledge_web_search_results", sa.Column("previous_result", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.alter_column("knowledge_web_search_runs", "provider",
                    existing_type=sa.String(length=40), server_default="brave")
    op.drop_column("knowledge_web_search_results", "previous_result")
    op.drop_constraint("ck_knowledge_web_search_runs_effective_depth",
                       "knowledge_web_search_runs", type_="check")
    op.drop_column("knowledge_web_search_runs", "expansion_completed")
    op.drop_column("knowledge_web_search_runs", "provider_statuses")
    op.drop_column("knowledge_web_search_runs", "effective_depth")
    op.drop_column("knowledge_web_search_runs", "processed_query_count")
