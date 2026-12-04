"""Persist chat research dispatch and worker lease state for crash recovery."""
import sqlalchemy as sa
from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_research_requests",
        sa.Column("last_dispatched_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "conversation_research_requests",
        sa.Column("lease_owner", sa.Uuid(as_uuid=True), nullable=True),
    )
    op.add_column(
        "conversation_research_requests",
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    # Give pre-migration workers a bounded grace period before a new worker retries their RUNNING rows.
    # The sentinel is intentionally not a live worker identity; old code does not inspect lease columns.
    op.execute("""
        UPDATE conversation_research_requests
           SET lease_owner = '00000000-0000-0000-0000-000000000000'::uuid,
               lease_expires_at = clock_timestamp() + interval '1 hour',
               last_dispatched_at = COALESCE(last_dispatched_at, updated_at, clock_timestamp())
         WHERE state = 'running'
    """)
    op.create_check_constraint(
        "ck_conversation_research_requests_lease_pair",
        "conversation_research_requests",
        "(lease_owner IS NULL) = (lease_expires_at IS NULL)",
    )
    op.create_index(
        "ix_conversation_research_recovery",
        "conversation_research_requests",
        ["state", "last_dispatched_at", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_conversation_research_recovery", table_name="conversation_research_requests")
    op.drop_constraint(
        "ck_conversation_research_requests_lease_pair",
        "conversation_research_requests",
        type_="check",
    )
    op.drop_column("conversation_research_requests", "lease_expires_at")
    op.drop_column("conversation_research_requests", "lease_owner")
    op.drop_column("conversation_research_requests", "last_dispatched_at")
