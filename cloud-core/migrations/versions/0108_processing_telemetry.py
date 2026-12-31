"""Processing progress telemetry events (master prompt section 11)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0108_processing_telemetry"
down_revision = "0107_processing_plans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "processing_progress_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sequence", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("event_type", sa.String(length=40), server_default="progress", nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["plan_id"], ["processing_plans.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_processing_progress_events_organization_id", "processing_progress_events", ["organization_id"])
    op.create_index("ix_processing_progress_events_plan_id", "processing_progress_events", ["plan_id"])
    op.create_index("ix_processing_progress_events_sequence", "processing_progress_events", ["sequence"])
    op.create_index("ix_processing_progress_events_org_plan_seq", "processing_progress_events",
                    ["organization_id", "plan_id", "sequence"])


def downgrade() -> None:
    op.drop_table("processing_progress_events")