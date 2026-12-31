"""Persist human review decisions for KTP Entity match suggestions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_entities_id_org_ko", "entities", ["id", "organization_id", "knowledge_object_id"],
    )
    op.create_unique_constraint(
        "uq_knowledge_transfer_packages_id_org_ko", "knowledge_transfer_packages",
        ["id", "organization_id", "knowledge_object_id"],
    )

    op.create_table(
        "entity_resolution_decisions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("package_id", sa.UUID(), nullable=False),
        sa.Column("knowledge_object_id", sa.UUID(), nullable=False),
        sa.Column("local_id", sa.String(length=120), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False),
        sa.Column("unknown_name", sa.String(length=500), nullable=False),
        sa.Column("candidate_entity_id", sa.UUID(), nullable=False),
        sa.Column("suggestion_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("decision", sa.String(length=30), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("reviewer_user_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('subject', 'object_entity')", name="ck_entity_resolution_decisions_role"),
        sa.CheckConstraint(
            "decision IN ('confirmed_match', 'rejected_match')",
            name="ck_entity_resolution_decisions_decision",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["package_id", "organization_id", "knowledge_object_id"],
            ["knowledge_transfer_packages.id", "knowledge_transfer_packages.organization_id",
             "knowledge_transfer_packages.knowledge_object_id"],
            ondelete="CASCADE", name="fk_entity_resolution_decisions_package_scope",
        ),
        sa.ForeignKeyConstraint(
            ["candidate_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="CASCADE", name="fk_entity_resolution_decisions_candidate_scope",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "package_id", "local_id", "role", "candidate_entity_id",
            name="uq_entity_resolution_decision_proposal",
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_entity_resolution_decisions_id_org"),
    )
    op.create_index(
        "ix_entity_resolution_decisions_organization_id", "entity_resolution_decisions", ["organization_id"],
    )
    op.create_index(
        "ix_entity_resolution_decisions_package", "entity_resolution_decisions", ["organization_id", "package_id"],
    )
    op.create_index(
        "ix_entity_resolution_decisions_reviewer_user_id", "entity_resolution_decisions", ["reviewer_user_id"],
    )

    op.create_table(
        "entity_resolution_review_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("decision_id", sa.UUID(), nullable=False),
        sa.Column("from_decision", sa.String(length=30), nullable=True),
        sa.Column("to_decision", sa.String(length=30), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "from_decision IS NULL OR from_decision IN ('confirmed_match', 'rejected_match')",
            name="ck_entity_resolution_review_events_from_decision",
        ),
        sa.CheckConstraint(
            "to_decision IN ('confirmed_match', 'rejected_match')",
            name="ck_entity_resolution_review_events_to_decision",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["decision_id", "organization_id"],
            ["entity_resolution_decisions.id", "entity_resolution_decisions.organization_id"],
            ondelete="CASCADE", name="fk_entity_resolution_review_events_decision_scope",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_entity_resolution_review_events_organization_id", "entity_resolution_review_events", ["organization_id"],
    )
    op.create_index(
        "ix_entity_resolution_review_events_actor_user_id", "entity_resolution_review_events", ["actor_user_id"],
    )
    op.create_index(
        "ix_entity_resolution_review_events_decision_created", "entity_resolution_review_events",
        ["decision_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("entity_resolution_review_events")
    op.drop_table("entity_resolution_decisions")
    op.drop_constraint("uq_knowledge_transfer_packages_id_org_ko", "knowledge_transfer_packages", type_="unique")
    op.drop_constraint("uq_entities_id_org_ko", "entities", type_="unique")
