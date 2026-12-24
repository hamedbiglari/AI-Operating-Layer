"""Explicit, revocable, chat-only sharing of a knowledge object."""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, TIMESTAMP, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeObjectShare(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_object_shares"
    __table_args__ = (
        UniqueConstraint("organization_id", "knowledge_object_id", "recipient_user_id",
                         name="uq_knowledge_object_shares_recipient"),
        ForeignKeyConstraint(["knowledge_object_id", "organization_id"],
                             ["knowledge_objects.id", "knowledge_objects.organization_id"],
                             ondelete="CASCADE", name="fk_ko_shares_object_org"),
        ForeignKeyConstraint(["owner_user_id", "organization_id"], ["users.id", "users.organization_id"],
                             ondelete="CASCADE", name="fk_ko_shares_owner_org"),
        ForeignKeyConstraint(["recipient_user_id", "organization_id"], ["users.id", "users.organization_id"],
                             ondelete="CASCADE", name="fk_ko_shares_recipient_org"),
        CheckConstraint("owner_user_id <> recipient_user_id", name="ck_ko_shares_not_self"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True, index=True)
