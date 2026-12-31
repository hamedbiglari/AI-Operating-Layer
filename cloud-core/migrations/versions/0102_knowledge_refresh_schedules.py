"""Persist timezone-aware per-knowledge discovery/recheck schedules."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0102_refresh_schedules"
down_revision = "0101_search_depth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_refresh_schedules",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("frequency", sa.String(length=20), server_default="manual", nullable=False),
        sa.Column("timezone_name", sa.String(length=80), server_default="UTC", nullable=False),
        sa.Column("local_time", sa.String(length=5), server_default="03:00", nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=True),
        sa.Column("day_of_month", sa.SmallInteger(), nullable=True),
        sa.Column("interval_days", sa.Integer(), nullable=True),
        sa.Column("run_mode", sa.String(length=20), server_default="both", nullable=False),
        sa.Column("requested_depth", sa.Integer(), server_default="20", nullable=False),
        sa.Column("country", sa.String(length=3), server_default="US", nullable=False),
        sa.Column("search_lang", sa.String(length=12), server_default="en", nullable=False),
        sa.Column("status", sa.String(length=12), server_default="paused", nullable=False),
        sa.Column("auto_process_authorized", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("next_run_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_run_ids", postgresql.JSONB(astext_type=sa.Text()),
                  server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["owner_user_id", "organization_id"], ["users.id", "users.organization_id"],
            name="fk_knowledge_refresh_schedule_owner_org", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_object_id", "organization_id"],
            ["knowledge_objects.id", "knowledge_objects.organization_id"],
            name="fk_knowledge_refresh_schedule_knowledge_org", ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "knowledge_object_id",
                            name="uq_knowledge_refresh_schedule_knowledge"),
        sa.CheckConstraint(
            "frequency IN ('manual','daily','weekly','monthly','quarterly','semiannual','annual','custom')",
            name="ck_knowledge_refresh_schedule_frequency",
        ),
        sa.CheckConstraint("run_mode IN ('recheck_urls','discover','both')",
                           name="ck_knowledge_refresh_schedule_mode"),
        sa.CheckConstraint("status IN ('active','paused','cancelled')",
                           name="ck_knowledge_refresh_schedule_status"),
        sa.CheckConstraint("requested_depth BETWEEN 1 AND 50000",
                           name="ck_knowledge_refresh_schedule_depth"),
        sa.CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6",
                           name="ck_knowledge_refresh_schedule_weekday"),
        sa.CheckConstraint("day_of_month IS NULL OR day_of_month BETWEEN 1 AND 28",
                           name="ck_knowledge_refresh_schedule_monthday"),
        sa.CheckConstraint("interval_days IS NULL OR interval_days BETWEEN 1 AND 3650",
                           name="ck_knowledge_refresh_schedule_interval"),
    )
    op.create_index("ix_knowledge_refresh_schedules_organization_id", "knowledge_refresh_schedules", ["organization_id"])
    op.create_index("ix_knowledge_refresh_schedules_owner_user_id", "knowledge_refresh_schedules", ["owner_user_id"])
    op.create_index("ix_knowledge_refresh_schedules_knowledge_object_id", "knowledge_refresh_schedules", ["knowledge_object_id"])
    op.create_index("ix_knowledge_refresh_schedules_next_run_at", "knowledge_refresh_schedules", ["next_run_at"])
    op.create_index("ix_knowledge_refresh_schedules_due", "knowledge_refresh_schedules", ["status", "next_run_at"])


def downgrade() -> None:
    op.drop_index("ix_knowledge_refresh_schedules_due", table_name="knowledge_refresh_schedules")
    op.drop_index("ix_knowledge_refresh_schedules_next_run_at", table_name="knowledge_refresh_schedules")
    op.drop_index("ix_knowledge_refresh_schedules_knowledge_object_id", table_name="knowledge_refresh_schedules")
    op.drop_index("ix_knowledge_refresh_schedules_owner_user_id", table_name="knowledge_refresh_schedules")
    op.drop_index("ix_knowledge_refresh_schedules_organization_id", table_name="knowledge_refresh_schedules")
    op.drop_table("knowledge_refresh_schedules")
