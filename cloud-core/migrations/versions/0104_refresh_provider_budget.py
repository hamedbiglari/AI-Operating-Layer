"""Bound provider requests for scheduled knowledge refresh runs."""

from alembic import op
import sqlalchemy as sa

revision = "0104_refresh_provider_budget"
down_revision = "0103_refresh_schedule_budgets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_refresh_schedules",
        sa.Column("max_provider_requests_per_run", sa.Integer(), server_default="100", nullable=False),
    )
    op.create_check_constraint(
        "ck_knowledge_refresh_schedule_provider_budget", "knowledge_refresh_schedules",
        "max_provider_requests_per_run BETWEEN 1 AND 10000",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_knowledge_refresh_schedule_provider_budget", "knowledge_refresh_schedules", type_="check",
    )
    op.drop_column("knowledge_refresh_schedules", "max_provider_requests_per_run")
