"""Adaptive model escalation engine: policies and recorded escalation events (master prompt section 16)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0110_escalation"
down_revision = "0109_model_registry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_escalation_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("max_escalations", sa.Integer(), server_default="3", nullable=False),
        sa.Column("allow_paid_escalation", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("max_cost_per_job", sa.Numeric(12, 4), nullable=True),
        sa.Column("rules", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "organization_id", name="uq_ai_escalation_policies_id_organization_id"),
        sa.UniqueConstraint("organization_id", "name", name="uq_ai_escalation_policies_name"),
        sa.CheckConstraint("max_escalations >= 0 AND max_escalations <= 20", name="max_escalations_range"),
    )
    op.create_index("ix_ai_escalation_policies_organization_id", "ai_escalation_policies", ["organization_id"])
    op.create_table(
        "ai_escalation_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("policy_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("job_key", sa.String(length=200), nullable=True),
        sa.Column("trigger", sa.String(length=60), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("previous_model", sa.String(length=160), nullable=True),
        sa.Column("previous_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("selected_model", sa.String(length=160), nullable=True),
        sa.Column("selected_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("escalation_index", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_escalation_events_organization_id", "ai_escalation_events", ["organization_id"])
    op.create_index("ix_ai_escalation_events_job", "ai_escalation_events", ["organization_id", "job_key"])
    op.add_column("ai_routing_policies", sa.Column("escalation_policy_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_ai_routing_policies_escalation", "ai_routing_policies", "ai_escalation_policies",
                          ["escalation_policy_id", "organization_id"], ["id", "organization_id"],
                          ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("fk_ai_routing_policies_escalation", "ai_routing_policies", type_="foreignkey")
    op.drop_column("ai_routing_policies", "escalation_policy_id")
    op.drop_index("ix_ai_escalation_events_job", table_name="ai_escalation_events")
    op.drop_index("ix_ai_escalation_events_organization_id", table_name="ai_escalation_events")
    op.drop_table("ai_escalation_events")
    op.drop_index("ix_ai_escalation_policies_organization_id", table_name="ai_escalation_policies")
    op.drop_table("ai_escalation_policies")
