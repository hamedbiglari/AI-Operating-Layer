"""Add fail-closed per-user ownership to source and knowledge roots.

Revision ID: 0079
Revises: 0078
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0079"
down_revision: Union[str, None] = "0078"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Keep the new columns nullable: rows whose creator cannot be proved from
    # an authoritative record remain quarantined (owner_user_id IS NULL).
    op.add_column("sources", sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("knowledge_objects", sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index("ix_sources_owner_user_id", "sources", ["owner_user_id"])
    op.create_index("ix_knowledge_objects_owner_user_id", "knowledge_objects", ["owner_user_id"])
    op.create_foreign_key(
        "fk_sources_owner_user_id_users", "sources", "users", ["owner_user_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "fk_knowledge_objects_owner_user_id_users", "knowledge_objects", "users",
        ["owner_user_id"], ["id"], ondelete="SET NULL",
    )

    # A source is assigned only when its creation audit records identify one
    # creator in the same organization. Missing or conflicting history stays
    # private and inaccessible until explicitly resolved.
    op.execute(sa.text("""
        WITH source_creators AS (
            SELECT organization_id, resource_id,
                   min(user_id::text)::uuid AS owner_user_id
            FROM audit_logs
            WHERE action = 'source.created'
              AND resource_type = 'source'
              AND resource_id IS NOT NULL
              AND user_id IS NOT NULL
            GROUP BY organization_id, resource_id
            HAVING count(DISTINCT user_id) = 1
        )
        UPDATE sources AS s
        SET owner_user_id = c.owner_user_id
        FROM source_creators AS c
        JOIN users AS u ON u.id = c.owner_user_id AND u.organization_id = c.organization_id
        WHERE s.id = c.resource_id AND s.organization_id = c.organization_id
    """))

    # Version 1 is the immutable creation snapshot for a KnowledgeObject.
    # Assign only when that snapshot has one creator belonging to the same org.
    op.execute(sa.text("""
        WITH knowledge_creators AS (
            SELECT kv.organization_id, kv.knowledge_object_id,
                   min(kv.created_by::text)::uuid AS owner_user_id
            FROM knowledge_versions AS kv
            WHERE kv.version = 1 AND kv.created_by IS NOT NULL
            GROUP BY kv.organization_id, kv.knowledge_object_id
            HAVING count(DISTINCT kv.created_by) = 1
        )
        UPDATE knowledge_objects AS ko
        SET owner_user_id = c.owner_user_id
        FROM knowledge_creators AS c
        JOIN users AS u ON u.id = c.owner_user_id AND u.organization_id = c.organization_id
        WHERE ko.id = c.knowledge_object_id AND ko.organization_id = c.organization_id
    """))


def downgrade() -> None:
    op.drop_constraint("fk_knowledge_objects_owner_user_id_users", "knowledge_objects", type_="foreignkey")
    op.drop_constraint("fk_sources_owner_user_id_users", "sources", type_="foreignkey")
    op.drop_index("ix_knowledge_objects_owner_user_id", table_name="knowledge_objects")
    op.drop_index("ix_sources_owner_user_id", table_name="sources")
    op.drop_column("knowledge_objects", "owner_user_id")
    op.drop_column("sources", "owner_user_id")
