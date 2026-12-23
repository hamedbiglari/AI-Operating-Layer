"""Add graph revisions, Entity alias provenance, and conflict-linked gaps."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_graph_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("knowledge_object_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("change_summary", sa.String(length=500), nullable=False),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("version > 0", name="ck_knowledge_graph_versions_positive_version"),
        sa.CheckConstraint(
            "jsonb_typeof(changes) = 'array' AND jsonb_array_length(changes) > 0",
            name="ck_knowledge_graph_versions_nonempty_changes",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["knowledge_object_id", "organization_id"],
            ["knowledge_objects.id", "knowledge_objects.organization_id"],
            ondelete="CASCADE", name="fk_knowledge_graph_versions_object_scope",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("knowledge_object_id", "version", name="uq_knowledge_graph_versions_object_version"),
    )
    for column in ("organization_id", "knowledge_object_id", "created_by"):
        op.create_index("ix_knowledge_graph_versions_" + column, "knowledge_graph_versions", [column])
    op.create_index(
        "ix_knowledge_graph_versions_topic_created", "knowledge_graph_versions",
        ["organization_id", "knowledge_object_id", "created_at"],
    )

    op.create_table(
        "entity_alias_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("knowledge_object_id", sa.UUID(), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("alias_label", sa.String(length=500), nullable=False),
        sa.Column("normalized_key", sa.String(length=500), nullable=True),
        sa.Column("event_type", sa.String(length=30), nullable=False),
        sa.Column("origin", sa.String(length=30), nullable=False),
        sa.Column("source_entity_id", sa.UUID(), nullable=True),
        sa.Column("merge_event_id", sa.UUID(), nullable=True),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('added', 'removed', 'inherited', 'legacy_observed')",
            name="ck_entity_alias_events_event_type",
        ),
        sa.CheckConstraint(
            "origin IN ('editor', 'entity_merge', 'legacy_unattributed')",
            name="ck_entity_alias_events_origin",
        ),
        sa.CheckConstraint(
            "(event_type = 'inherited' AND origin = 'entity_merge' AND source_entity_id IS NOT NULL AND merge_event_id IS NOT NULL) OR "
            "(event_type = 'legacy_observed' AND origin = 'legacy_unattributed') OR "
            "(event_type IN ('added', 'removed') AND origin = 'editor')",
            name="ck_entity_alias_events_event_origin_matches",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["merge_event_id"], ["entity_merge_events.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="CASCADE", name="fk_entity_alias_events_entity_scope",
        ),
        sa.ForeignKeyConstraint(
            ["source_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="RESTRICT", name="fk_entity_alias_events_source_entity_scope",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("organization_id", "knowledge_object_id", "entity_id", "actor_user_id"):
        op.create_index("ix_entity_alias_events_" + column, "entity_alias_events", [column])
    op.create_index("ix_entity_alias_events_entity_created", "entity_alias_events", ["entity_id", "created_at", "id"])
    op.create_index("ix_entity_alias_events_topic", "entity_alias_events", ["organization_id", "knowledge_object_id", "created_at"])
    op.execute(
        """
        INSERT INTO entity_alias_events (
            id, organization_id, knowledge_object_id, entity_id, alias_label, normalized_key,
            event_type, origin, source_entity_id, merge_event_id, actor_user_id, notes, created_at, updated_at
        )
        SELECT gen_random_uuid(), e.organization_id, e.knowledge_object_id, e.id, a.alias_label, NULL,
               'legacy_observed', 'legacy_unattributed', NULL, NULL, NULL,
               'Backfilled from entities.aliases; original authorship and timestamp are unavailable.', now(), now()
        FROM entities AS e
        CROSS JOIN LATERAL jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(e.aliases) = 'array' THEN e.aliases ELSE '[]'::jsonb END
        ) AS a(alias_label)
        """
    )

    op.create_unique_constraint(
        "uq_evidence_conflicts_id_org_topic", "evidence_conflicts",
        ["id", "organization_id", "knowledge_object_id"],
    )
    op.add_column("knowledge_gaps", sa.Column("source_evidence_conflict_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_knowledge_gaps_source_conflict_scope", "knowledge_gaps", "evidence_conflicts",
        ["source_evidence_conflict_id", "organization_id", "knowledge_object_id"],
        ["id", "organization_id", "knowledge_object_id"], ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_knowledge_gaps_source_conflict", "knowledge_gaps", ["source_evidence_conflict_id"],
    )
    op.create_index("ix_knowledge_gaps_source_evidence_conflict_id", "knowledge_gaps", ["source_evidence_conflict_id"])


def downgrade() -> None:
    op.drop_index("ix_knowledge_gaps_source_evidence_conflict_id", table_name="knowledge_gaps")
    op.drop_constraint("uq_knowledge_gaps_source_conflict", "knowledge_gaps", type_="unique")
    op.drop_constraint("fk_knowledge_gaps_source_conflict_scope", "knowledge_gaps", type_="foreignkey")
    op.drop_column("knowledge_gaps", "source_evidence_conflict_id")
    op.drop_constraint("uq_evidence_conflicts_id_org_topic", "evidence_conflicts", type_="unique")
    op.drop_table("entity_alias_events")
    op.drop_table("knowledge_graph_versions")
