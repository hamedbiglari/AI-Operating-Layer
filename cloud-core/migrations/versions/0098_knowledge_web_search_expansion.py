"""Support related-query expansion in knowledge web searches.

Revision ID: 0098_knowledge_web_search_expansion
Revises: 0097_knowledge_web_search
"""
from alembic import op
import sqlalchemy as sa


revision = "0098_knowledge_web_search_expansion"
down_revision = "0097_knowledge_web_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_web_search_runs",
        sa.Column("query_expansion_limit", sa.Integer(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        "ck_knowledge_web_search_runs_expansion_limit",
        "knowledge_web_search_runs",
        "query_expansion_limit BETWEEN 0 AND 20",
    )
    op.alter_column(
        "knowledge_web_search_runs",
        "query_expansion_limit",
        server_default="20",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_knowledge_web_search_runs_expansion_limit",
        "knowledge_web_search_runs",
        type_="check",
    )
    op.drop_column("knowledge_web_search_runs", "query_expansion_limit")
