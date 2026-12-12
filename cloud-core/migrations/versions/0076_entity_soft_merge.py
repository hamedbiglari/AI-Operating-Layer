"""Add redirect-safe Entity merge state and immutable merge snapshots."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("entities", sa.Column("merged_into_entity_id", sa.UUID(), nullable=True))
    op.add_column("entities", sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("entities", sa.Column("merged_by_user_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_entities_merged_into_same_topic", "entities", "entities",
        ["merged_into_entity_id", "organization_id", "knowledge_object_id"],
        ["id", "organization_id", "knowledge_object_id"], ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_entities_merged_by_user_id_users", "entities", "users", ["merged_by_user_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_entities_merged_into_entity_id", "entities", ["merged_into_entity_id"])

    op.create_table(
        "entity_merge_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("knowledge_object_id", sa.UUID(), nullable=False),
        sa.Column("source_entity_id", sa.UUID(), nullable=False),
        sa.Column("target_entity_id", sa.UUID(), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("source_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("target_before_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("target_after_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("impact_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("source_entity_id <> target_entity_id", name="ck_entity_merge_events_different_entities"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["source_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="RESTRICT", name="fk_entity_merge_events_source_scope",
        ),
        sa.ForeignKeyConstraint(
            ["target_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="RESTRICT", name="fk_entity_merge_events_target_scope",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_entity_id", name="uq_entity_merge_events_source"),
    )
    for column in ("organization_id", "knowledge_object_id", "source_entity_id", "target_entity_id", "actor_user_id"):
        op.create_index("ix_entity_merge_events_" + column, "entity_merge_events", [column])
    op.create_index(
        "ix_entity_merge_events_topic_created", "entity_merge_events",
        ["organization_id", "knowledge_object_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("entity_merge_events")
    op.drop_index("ix_entities_merged_into_entity_id", table_name="entities")
    op.drop_constraint("fk_entities_merged_by_user_id_users", "entities", type_="foreignkey")
    op.drop_constraint("fk_entities_merged_into_same_topic", "entities", type_="foreignkey")
    op.drop_column("entities", "merged_by_user_id")
    op.drop_column("entities", "merged_at")
    op.drop_column("entities", "merged_into_entity_id")
