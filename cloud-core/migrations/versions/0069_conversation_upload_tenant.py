"""Give private uploads the same tenant as their parent conversation."""

import sqlalchemy as sa
from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None

_PARENT_KEY = "uq_conversations_id_organization_id"
_UPLOAD_FK = "fk_conversation_uploads_conversation_id_conversations"


def upgrade() -> None:
    op.add_column("conversation_uploads", sa.Column("organization_id", sa.UUID(), nullable=True))
    op.execute("""
        UPDATE conversation_uploads AS upload
        SET organization_id = conversation.organization_id
        FROM conversations AS conversation
        WHERE conversation.id = upload.conversation_id
    """)
    op.alter_column("conversation_uploads", "organization_id", nullable=False)
    op.create_unique_constraint(_PARENT_KEY, "conversations", ["id", "organization_id"])
    op.drop_constraint(_UPLOAD_FK, "conversation_uploads", type_="foreignkey")
    op.create_foreign_key(
        _UPLOAD_FK, "conversation_uploads", "conversations",
        ["conversation_id", "organization_id"], ["id", "organization_id"], ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(_UPLOAD_FK, "conversation_uploads", type_="foreignkey")
    op.create_foreign_key(
        _UPLOAD_FK, "conversation_uploads", "conversations", ["conversation_id"], ["id"], ondelete="CASCADE",
    )
    op.drop_constraint(_PARENT_KEY, "conversations", type_="unique")
    op.drop_column("conversation_uploads", "organization_id")
