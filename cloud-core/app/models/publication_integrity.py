"""Scientific publication integrity and retraction detection (master prompt section 20).

Publication integrity is tracked INDEPENDENTLY from document-processing status.
A document can be fully extracted and still be scientifically ineligible because
the underlying article was formally retracted. This module holds the status
vocabulary, the deterministic classification helpers, and the durable record
table that stores each verification event with its provenance.

Design rules kept here:

* ``NOT_RETRACTED`` means "no retraction identified by the configured verification
  sources at the recorded verification time" -- never "scientifically valid".
* Only ``NOT_RETRACTED`` is eligible to contribute reported findings to scientific
  conclusions. Everything else is excluded or routed to review.
* Restricted contextual / methodological use is a separate classification from
  valid scientific evidence and is governed by the retraction reason.
"""
from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import TIMESTAMP, CheckConstraint, Date, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class PublicationIntegrityStatus(str, enum.Enum):
    """Publication integrity vocabulary (master prompt section 20.4)."""

    NOT_RETRACTED = "not_retracted"
    RETRACTED = "retracted"
    PARTIALLY_RETRACTED = "partially_retracted"
    EXPRESSION_OF_CONCERN = "expression_of_concern"
    CORRECTED = "corrected"
    WITHDRAWN = "withdrawn"
    STATUS_UNKNOWN = "status_unknown"
    VERIFICATION_PENDING = "verification_pending"
    VERIFICATION_FAILED = "verification_failed"
    MANUAL_REVIEW_REQUIRED = "manual_review_required"


ALL_INTEGRITY_STATUSES = tuple(s.value for s in PublicationIntegrityStatus)

# Only a confirmed non-retracted publication may contribute reported findings.
SCIENTIFIC_EVIDENCE_ELIGIBLE_STATUSES = frozenset({PublicationIntegrityStatus.NOT_RETRACTED})

# Statuses that formally invalidate reported findings (section 20.5).
RETRACTED_STATUSES = frozenset({
    PublicationIntegrityStatus.RETRACTED,
    PublicationIntegrityStatus.PARTIALLY_RETRACTED,
    PublicationIntegrityStatus.WITHDRAWN,
})

# SQL-friendly tuple of the retracted-family values (section 20.5 exclusion filters).
RETRACTED_STATUS_VALUES = tuple(s.value for s in RETRACTED_STATUSES)

# Statuses that must not be treated as verified and require a human decision.
REVIEW_REQUIRED_STATUSES = frozenset({
    PublicationIntegrityStatus.EXPRESSION_OF_CONCERN,
    PublicationIntegrityStatus.CORRECTED,
    PublicationIntegrityStatus.STATUS_UNKNOWN,
    PublicationIntegrityStatus.VERIFICATION_FAILED,
    PublicationIntegrityStatus.MANUAL_REVIEW_REQUIRED,
    PublicationIntegrityStatus.VERIFICATION_PENDING,
})

# Retraction reasons that also invalidate methodology / problem-statement use (20.6).
METHODOLOGY_INVALIDATING_REASONS = frozenset({
    "methodology",
    "experimental_design",
    "fabricated_procedures",
    "ethical_violation",
    "unreliable_materials",
    "unreliable_methods",
    "misrepresented_procedures",
})

# Non-result sections that may be examined for restricted contextual use (20.6).
RESTRICTED_USE_SECTIONS = frozenset({
    "introduction",
    "background",
    "problem_statement",
    "research_objectives",
    "research_questions",
    "materials_and_methods",
    "experimental_design",
    "study_protocols",
    "methodological_descriptions",
})

# Sections whose use additionally depends on the documented retraction reason.
METHODOLOGY_SECTIONS = frozenset({
    "materials_and_methods",
    "experimental_design",
    "study_protocols",
    "methodological_descriptions",
})


def _q(values) -> str:  # noqa: ANN001, ANN202
    return ", ".join(f"'{v}'" for v in values)


def is_evidence_eligible(status: PublicationIntegrityStatus | str) -> bool:
    """True only for a confirmed non-retracted publication."""
    return PublicationIntegrityStatus(status) in SCIENTIFIC_EVIDENCE_ELIGIBLE_STATUSES


def is_retracted(status: PublicationIntegrityStatus | str) -> bool:
    """True for statuses that formally invalidate reported findings."""
    return PublicationIntegrityStatus(status) in RETRACTED_STATUSES


def requires_review(status: PublicationIntegrityStatus | str) -> bool:
    """True when the status cannot be treated as verified without human review."""
    return PublicationIntegrityStatus(status) in REVIEW_REQUIRED_STATUSES


@dataclass(frozen=True)
class RestrictedUseDecision:
    """Outcome of deciding whether a retracted publication's section may be examined."""

    contextual_use: bool
    methodological_use: bool
    reason: str


def restricted_use_decision(
    status: PublicationIntegrityStatus | str,
    *,
    section: str | None,
    retraction_reason: str | None,
) -> RestrictedUseDecision:
    """Decide restricted contextual/methodological use for a retracted article (20.6).

    Conservative by construction:
    * Only retracted-family statuses may ever be examined, and never as evidence.
    * Unknown or missing section boundaries -> no release at all.
    * Methodology sections are blocked when the retraction reason implicates the
      methodology, and when the reason is unknown (requires review).
    """
    status = PublicationIntegrityStatus(status)
    if status not in RETRACTED_STATUSES:
        return RestrictedUseDecision(False, False, "not_a_retracted_publication")
    if not section:
        return RestrictedUseDecision(False, False, "section_boundary_unidentified")
    section_key = section.strip().lower()
    if section_key not in RESTRICTED_USE_SECTIONS:
        return RestrictedUseDecision(False, False, "section_not_permitted_for_restricted_use")

    reason_key = (retraction_reason or "").strip().lower()
    if section_key in METHODOLOGY_SECTIONS:
        if not reason_key:
            return RestrictedUseDecision(True, False, "methodology_use_requires_review_unknown_reason")
        if reason_key in METHODOLOGY_INVALIDATING_REASONS:
            return RestrictedUseDecision(True, False, "methodology_invalidated_by_retraction_reason")
        return RestrictedUseDecision(True, True, "methodology_permitted_after_reason_review")

    return RestrictedUseDecision(True, False, "contextual_use_permitted")


class PublicationIntegrityRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One publication-integrity verification event for one source.

    Rows are append-only history: the current status of a source is its most
    recent record by ``verification_timestamp``. Earlier records are retained so
    a later retraction never erases the earlier "not retracted at time T" fact.
    """

    __tablename__ = "publication_integrity_records"
    __table_args__ = (
        CheckConstraint(f"status IN ({_q(ALL_INTEGRITY_STATUSES)})", name="status"),
        CheckConstraint(
            "matching_confidence IS NULL OR (matching_confidence >= 0 AND matching_confidence <= 1)",
            name="matching_confidence_unit_interval",
        ),
        Index("ix_publication_integrity_org_source", "organization_id", "source_id", "verification_timestamp"),
        Index("ix_publication_integrity_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id", ondelete="CASCADE"), nullable=False, index=True
    )

    status: Mapped[str] = mapped_column(String(40), nullable=False)

    # Identifiers used to resolve the publication (any subset may be present).
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pmid: Mapped[str | None] = mapped_column(String(50), nullable=True)
    pmcid: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Provenance of this verification.
    verification_source: Mapped[str] = mapped_column(String(100), nullable=False)
    verification_timestamp: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    matching_confidence: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    supporting_evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")

    # Retraction details where available.
    retraction_notice_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    retraction_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    retraction_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
