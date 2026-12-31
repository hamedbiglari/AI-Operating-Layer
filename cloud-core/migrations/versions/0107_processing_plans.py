"""Versioned processing plans + dependency-aware tasks (master prompt section 8)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0107_processing_plans"
down_revision = "0106_publication_integrity"
branch_labels = None
depends_on = None

_PLAN_STATUSES = "'draft','approved','running','paused','completed','cancelled','failed'"
_MODES = "'complete','progressive'"
_TASK_STATUSES = "'pending','running','succeeded','failed','skipped','cancelled','needs_review'"


def upgrade() -> None:
    op.create_table(
        "processing_plans",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("job_id", sa.String(length=100), nullable=True),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("processing_mode", sa.String(length=20), nullable=False),
        sa.Column("selected_source_ids", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("processing_stages", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("task_dependencies", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("integrity_verification_required", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("evidence_eligibility_required", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("retry_policy", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("user_approvals", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("execution_status", sa.String(length=20), nullable=False),
        sa.Column("checkpoint_refs", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["knowledge_object_id"], ["knowledge_objects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "knowledge_object_id", "plan_version",
                            name="uq_processing_plans_org_ko_version"),
        sa.CheckConstraint(f"processing_mode IN ({_MODES})", name="processing_mode"),
        sa.CheckConstraint(f"execution_status IN ({_PLAN_STATUSES})", name="execution_status"),
    )
    op.create_index("ix_processing_plans_organization_id", "processing_plans", ["organization_id"])
    op.create_index("ix_processing_plans_owner_user_id", "processing_plans", ["owner_user_id"])
    op.create_index("ix_processing_plans_knowledge_object_id", "processing_plans", ["knowledge_object_id"])
    op.create_index("ix_processing_plans_job_id", "processing_plans", ["job_id"])
    op.create_index("ix_processing_plans_org_status", "processing_plans", ["organization_id", "execution_status"])

    op.create_table(
        "processing_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("task_key", sa.String(length=120), nullable=False),
        sa.Column("stage", sa.String(length=60), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("depends_on", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("condition", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("checkpoint_ref", sa.String(length=200), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("lease_owner", sa.String(length=120), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["plan_id"], ["processing_plans.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id", "task_key", name="uq_processing_tasks_plan_key"),
        sa.CheckConstraint(f"status IN ({_TASK_STATUSES})", name="status"),
    )
    op.create_index("ix_processing_tasks_organization_id", "processing_tasks", ["organization_id"])
    op.create_index("ix_processing_tasks_plan_id", "processing_tasks", ["plan_id"])
    op.create_index("ix_processing_tasks_plan_status", "processing_tasks", ["plan_id", "status"])


def downgrade() -> None:
    op.drop_table("processing_tasks")
    op.drop_table("processing_plans")
