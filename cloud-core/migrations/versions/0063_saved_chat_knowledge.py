"""Store explicitly saved chat knowledge independently of conversation deletion.

Revision ID: 0063
Revises: 0062
"""

import sqlalchemy as sa
from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_chat_knowledge",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("organization_id", sa.UUID(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("origin_message_id", sa.UUID(), nullable=False),
        sa.Column("answer_text", sa.Text(), nullable=False),
        sa.Column("answer_state", sa.String(30), nullable=False),
        sa.Column("limitation", sa.Text(), nullable=True),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"],
                                name="fk_saved_chat_knowledge_owner", ondelete="CASCADE"),
        sa.UniqueConstraint("organization_id", "user_id", "origin_message_id",
                            name="uq_saved_chat_knowledge_origin"),
    )
    op.create_index("ix_saved_chat_knowledge_owner", "saved_chat_knowledge",
                    ["organization_id", "user_id", "created_at"])


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM saved_chat_knowledge) THEN
                RAISE EXCEPTION 'Unsafe downgrade: saved chat knowledge exists';
            END IF;
        END;
        $$;
    """)
    op.drop_table("saved_chat_knowledge")
