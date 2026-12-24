"""Allow budget-bounded deep discovery and persist provider limitations."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0101_search_depth"
down_revision = "0100_refresh_options"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_knowledge_web_search_runs_depth", "knowledge_web_search_runs", type_="check")
    op.create_check_constraint("ck_knowledge_web_search_runs_depth", "knowledge_web_search_runs",
                               "requested_depth BETWEEN 1 AND 50000")
    op.add_column(
        "knowledge_web_search_runs",
        sa.Column("discovery_metadata", postgresql.JSONB(astext_type=sa.Text()),
                  server_default=sa.text("'{}'::jsonb"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("knowledge_web_search_runs", "discovery_metadata")
    op.drop_constraint("ck_knowledge_web_search_runs_depth", "knowledge_web_search_runs", type_="check")
    op.create_check_constraint("ck_knowledge_web_search_runs_depth", "knowledge_web_search_runs",
                               "requested_depth BETWEEN 1 AND 200")
