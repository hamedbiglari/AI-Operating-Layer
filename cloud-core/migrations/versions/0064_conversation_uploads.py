"""Store private uploads with their conversation lifecycle.

Revision ID: 0064
Revises: 0063
"""

import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversation_uploads",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("conversation_id", sa.UUID(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("octet_length(content) BETWEEN 1 AND 5242880", name="content_size"),
    )
    op.create_index("ix_conversation_uploads_thread", "conversation_uploads", ["conversation_id", "created_at"])


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM conversation_uploads) THEN
                RAISE EXCEPTION 'Unsafe downgrade: conversation uploads exist';
            END IF;
        END;
        $$;
    """)
    op.drop_table("conversation_uploads")
