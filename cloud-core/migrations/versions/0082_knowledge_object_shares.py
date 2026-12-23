"""Add explicit, revocable chat sharing for knowledge objects.

Revision ID: 0082
Revises: 0081
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0082"
down_revision: Union[str, None] = "0081"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "knowledge_object_shares",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("knowledge_object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recipient_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_object_id", "organization_id"],
                                ["knowledge_objects.id", "knowledge_objects.organization_id"],
                                ondelete="CASCADE", name="fk_ko_shares_object_org"),
        sa.ForeignKeyConstraint(["owner_user_id", "organization_id"], ["users.id", "users.organization_id"],
                                ondelete="CASCADE", name="fk_ko_shares_owner_org"),
        sa.ForeignKeyConstraint(["recipient_user_id", "organization_id"], ["users.id", "users.organization_id"],
                                ondelete="CASCADE", name="fk_ko_shares_recipient_org"),
        sa.UniqueConstraint("organization_id", "knowledge_object_id", "recipient_user_id",
                            name="uq_knowledge_object_shares_recipient"),
        sa.CheckConstraint("owner_user_id <> recipient_user_id", name="ck_ko_shares_not_self"),
    )
    for column in ("organization_id", "knowledge_object_id", "owner_user_id", "recipient_user_id", "revoked_at"):
        op.create_index(f"ix_knowledge_object_shares_{column}", "knowledge_object_shares", [column])


def downgrade() -> None:
    for column in ("revoked_at", "recipient_user_id", "owner_user_id", "knowledge_object_id", "organization_id"):
        op.drop_index(f"ix_knowledge_object_shares_{column}", table_name="knowledge_object_shares")
    op.drop_table("knowledge_object_shares")
