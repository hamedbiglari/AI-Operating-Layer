"""Give graph edges fail-closed per-user ownership.

Revision ID: 0081
Revises: 0080
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0081"
down_revision: Union[str, None] = "0080"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("relationships", sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index("ix_relationships_owner_user_id", "relationships", ["owner_user_id"])
    op.create_foreign_key(
        "fk_relationships_owner_user_id_users", "relationships", "users",
        ["owner_user_id"], ["id"], ondelete="SET NULL",
    )

    # A claim projection inherits its owner's identity from its owning Knowledge Object.
    op.execute(sa.text("""
        UPDATE relationships AS r
        SET owner_user_id = ko.owner_user_id
        FROM claims AS c
        JOIN knowledge_objects AS ko
          ON ko.id = c.knowledge_object_id AND ko.organization_id = c.organization_id
        WHERE r.source_claim_id = c.id
          AND r.organization_id = c.organization_id
          AND ko.owner_user_id IS NOT NULL
    """))

    # A manually-created edge is assigned only when its creation audit row proves one same-tenant user.
    # Ambiguous, missing, or cross-tenant history stays NULL and therefore inaccessible.
    op.execute(sa.text("""
        WITH edge_creators AS (
            SELECT organization_id, resource_id,
                   min(user_id::text)::uuid AS owner_user_id
            FROM audit_logs
            WHERE action = 'relationship.created'
              AND resource_type = 'relationship'
              AND resource_id IS NOT NULL
              AND user_id IS NOT NULL
            GROUP BY organization_id, resource_id
            HAVING count(DISTINCT user_id) = 1
        )
        UPDATE relationships AS r
        SET owner_user_id = c.owner_user_id
        FROM edge_creators AS c
        JOIN users AS u ON u.id = c.owner_user_id AND u.organization_id = c.organization_id
        WHERE r.owner_user_id IS NULL
          AND r.id = c.resource_id
          AND r.organization_id = c.organization_id
    """))


def downgrade() -> None:
    op.drop_constraint("fk_relationships_owner_user_id_users", "relationships", type_="foreignkey")
    op.drop_index("ix_relationships_owner_user_id", table_name="relationships")
    op.drop_column("relationships", "owner_user_id")
