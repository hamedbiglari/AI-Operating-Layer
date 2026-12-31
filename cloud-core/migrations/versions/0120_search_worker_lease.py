"""Track the current search worker heartbeat independently of the run's start."""
import sqlalchemy as sa
from alembic import op

revision = "0120_search_worker_lease"
down_revision = "0119_promotional_budget"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("knowledge_web_search_runs", sa.Column("lease_at", sa.TIMESTAMP(timezone=True)))


def downgrade():
    op.drop_column("knowledge_web_search_runs", "lease_at")
