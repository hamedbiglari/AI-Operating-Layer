"""Persist per-run exhaustive refresh policy."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0100_refresh_options"
down_revision = "0099_lookup_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_web_search_runs",
        sa.Column("refresh_options", postgresql.JSONB(astext_type=sa.Text()),
                  server_default=sa.text("'{}'::jsonb"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("knowledge_web_search_runs", "refresh_options")
