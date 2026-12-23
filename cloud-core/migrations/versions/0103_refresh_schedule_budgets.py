"""Add bounded and expiring authorization to knowledge refresh schedules."""

from alembic import op
import sqlalchemy as sa

revision = "0103_refresh_schedule_budgets"
down_revision = "0102_refresh_schedules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("knowledge_refresh_schedules", sa.Column("month_of_year", sa.SmallInteger(), nullable=True))
    op.add_column(
        "knowledge_refresh_schedules",
        sa.Column("authorization_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "knowledge_refresh_schedules",
        sa.Column("max_sources_per_run", sa.Integer(), server_default="100", nullable=False),
    )
    op.create_check_constraint(
        "ck_knowledge_refresh_schedule_month", "knowledge_refresh_schedules",
        "month_of_year IS NULL OR month_of_year BETWEEN 1 AND 12",
    )
    op.create_check_constraint(
        "ck_knowledge_refresh_schedule_source_budget", "knowledge_refresh_schedules",
        "max_sources_per_run BETWEEN 1 AND 50000",
    )


def downgrade() -> None:
    op.drop_constraint("ck_knowledge_refresh_schedule_source_budget", "knowledge_refresh_schedules", type_="check")
    op.drop_constraint("ck_knowledge_refresh_schedule_month", "knowledge_refresh_schedules", type_="check")
    op.drop_column("knowledge_refresh_schedules", "max_sources_per_run")
    op.drop_column("knowledge_refresh_schedules", "authorization_expires_at")
    op.drop_column("knowledge_refresh_schedules", "month_of_year")
