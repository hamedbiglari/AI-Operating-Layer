"""Keep explicit chat request provenance on research tasks.

Revision ID: 0065
Revises: 0064
"""

import sqlalchemy as sa
from alembic import op

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("research_tasks", sa.Column("origin_chat_request_id", sa.UUID(), nullable=True))
    op.add_column("research_tasks", sa.Column("chat_deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_research_tasks_chat_request", "research_tasks",
                    ["organization_id", "origin_chat_request_id"])


def downgrade() -> None:
    op.drop_index("ix_research_tasks_chat_request", table_name="research_tasks")
    op.drop_column("research_tasks", "chat_deleted_at")
    op.drop_column("research_tasks", "origin_chat_request_id")
