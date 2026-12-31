"""Current human decision for a suggested KTP Entity match."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class EntityResolutionDecision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "entity_resolution_decisions"
    __table_args__ = (
        CheckConstraint("role IN ('subject', 'object_entity')", name="role"),
        CheckConstraint("decision IN ('confirmed_match', 'rejected_match')", name="decision"),
        UniqueConstraint(
            "package_id", "local_id", "role", "candidate_entity_id",
            name="uq_entity_resolution_decision_proposal",
        ),
        UniqueConstraint("id", "organization_id", name="uq_entity_resolution_decisions_id_org"),
        ForeignKeyConstraint(
            ["package_id", "organization_id", "knowledge_object_id"],
            ["knowledge_transfer_packages.id", "knowledge_transfer_packages.organization_id",
             "knowledge_transfer_packages.knowledge_object_id"],
            ondelete="CASCADE", name="fk_entity_resolution_decisions_package_scope",
        ),
        ForeignKeyConstraint(
            ["candidate_entity_id", "organization_id", "knowledge_object_id"],
            ["entities.id", "entities.organization_id", "entities.knowledge_object_id"],
            ondelete="CASCADE", name="fk_entity_resolution_decisions_candidate_scope",
        ),
        Index("ix_entity_resolution_decisions_package", "organization_id", "package_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    package_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    local_id: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    unknown_name: Mapped[str] = mapped_column(String(500), nullable=False)
    candidate_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    suggestion_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    decision: Mapped[str] = mapped_column(String(30), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False)
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True,
    )
