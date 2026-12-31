"""Add short-lived user consent for platform-admin metadata diagnostics.

Revision ID: 0083
Revises: 0082
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0083"
down_revision: Union[str, None] = "0082"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "support_access_grants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("granted_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_accessed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"],
                                ondelete="CASCADE", name="fk_support_access_grants_user_org"),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_support_access_grants_user"),
    )
    op.create_index("ix_support_access_grants_organization_id", "support_access_grants", ["organization_id"])
    op.create_index("ix_support_access_grants_user_id", "support_access_grants", ["user_id"])
    op.create_index("ix_support_access_grants_expires_at", "support_access_grants", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_support_access_grants_expires_at", table_name="support_access_grants")
    op.drop_index("ix_support_access_grants_user_id", table_name="support_access_grants")
    op.drop_index("ix_support_access_grants_organization_id", table_name="support_access_grants")
    op.drop_table("support_access_grants")
