"""Persistent, component-level completeness audit for source-grounded KTP jobs.

Rows retain the exact extracted source component and its hashes so an audit can
be replayed against the same snapshot. Deterministic span checks can establish
that a claim is linked to a component; they cannot establish semantic coverage
of every fact in that component, so such cases remain explicitly uncertain.
"""
import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

COMPONENT_AUDIT_DISPOSITIONS = (
    "pending", "represented", "duplicate", "contradictory", "irrelevant",
    "uncertain", "extraction_failed", "analysis_incomplete",
)
RESOLVED_COMPONENT_DISPOSITIONS = ("represented", "duplicate", "contradictory", "irrelevant")
MAX_COMPONENT_AUDIT_ATTEMPTS = 3


class KnowledgeComponentAudit(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One immutable processing/audit attempt for one supplied source component."""

    __tablename__ = "knowledge_component_audits"
    __table_args__ = (
        ForeignKeyConstraint(
            ["package_id", "organization_id", "knowledge_object_id"],
            ["knowledge_transfer_packages.id", "knowledge_transfer_packages.organization_id",
             "knowledge_transfer_packages.knowledge_object_id"],
            name="fk_knowledge_component_audits_package_scope", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["knowledge_object_id", "organization_id"],
            ["knowledge_objects.id", "knowledge_objects.organization_id"],
            name="fk_knowledge_component_audits_ko_scope", ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "knowledge_object_id", "item_key", "component_key",
                         "component_hash", "attempt", name="uq_knowledge_component_audit_attempt"),
        UniqueConstraint("package_id", "component_key", "component_hash",
                         name="uq_knowledge_component_audit_package_component"),
        CheckConstraint("disposition IN ('pending','represented','duplicate','contradictory','irrelevant',"
                        "'uncertain','extraction_failed','analysis_incomplete')", name="disposition"),
        CheckConstraint("attempt BETWEEN 1 AND 3", name="attempt_bounded"),
        CheckConstraint("disposition <> 'irrelevant' OR (review_reason IS NOT NULL AND reviewed_by_user_id IS NOT NULL)",
                        name="irrelevant_needs_review_reason"),
        CheckConstraint("component_hash ~ '^[0-9a-f]{64}$'", name="component_hash_sha256"),
        CheckConstraint("input_fingerprint IS NULL OR input_fingerprint ~ '^[0-9a-f]{64}$'",
                        name="input_fingerprint_sha256"),
        Index("ix_knowledge_component_audits_latest", "organization_id", "knowledge_object_id",
              "item_key", "component_key", "created_at"),
        Index("ix_knowledge_component_audits_package", "organization_id", "package_id", "disposition"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    package_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    item_key: Mapped[str] = mapped_column(String(200), nullable=False)
    audit_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, default=uuid.uuid4)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("sources.id", ondelete="SET NULL"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"))
    document_element_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_elements.id", ondelete="SET NULL"))
    document_chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_chunks.id", ondelete="SET NULL"))
    knowledge_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_versions.id", ondelete="SET NULL"))
    component_key: Mapped[str] = mapped_column(String(300), nullable=False)
    component_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    component_text: Mapped[str] = mapped_column(Text, nullable=False)
    component_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    input_fingerprint: Mapped[str | None] = mapped_column(String(64))
    disposition: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    exact_spans: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    claim_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    evidence_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    section_keys: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    model_name: Mapped[str | None] = mapped_column(String(200))
    prompt_version: Mapped[str] = mapped_column(String(80), nullable=False)
    processing_outcome: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True))
    review_reason: Mapped[str | None] = mapped_column(Text)
