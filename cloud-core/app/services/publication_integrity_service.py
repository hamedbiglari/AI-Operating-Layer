"""Publication integrity verification service (master prompt section 20).

This is the single place the source-processing pipeline asks "is this
publication formally retracted?". It:

1. builds a VerificationQuery from the Source's identifiers/metadata;
2. runs the configured verification providers (only when external verification
   is explicitly authorized);
3. aggregates the outcomes conservatively;
4. persists an append-only PublicationIntegrityRecord and updates the
   denormalized Source flags.

An unauthorized / unavailable verification is recorded as VERIFICATION_PENDING
and leaves the source NOT scientifically evidence-eligible. "Not checked" is
never treated as "not retracted".
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.publication_integrity.aggregate import aggregate
from app.integrations.publication_integrity.base import ProviderOutcome, VerificationQuery
from app.models.publication_integrity import (
    PublicationIntegrityRecord,
    PublicationIntegrityStatus as S,
    RestrictedUseDecision,
    is_evidence_eligible,
    is_retracted,
    restricted_use_decision,
)
from app.services.audit import record_audit_log


def source_excluded_from_scientific_use(source) -> bool:  # noqa: ANN001
    """True when a source's findings are formally invalidated (retracted family).

    Section 20.5 eligibility gate: a retracted / partially retracted / withdrawn
    publication may never contribute scientific evidence — not at creation, not
    at verification, and not in synthesis, graph or retrieval.
    """
    return is_retracted(source.publication_integrity_status)


ELIGIBILITY_ELIGIBLE = "eligible"
ELIGIBILITY_PENDING = "pending_verification"
ELIGIBILITY_REVIEW = "review_required"
ELIGIBILITY_EXCLUDED = "excluded"


def synthesis_eligibility(source) -> str:  # noqa: ANN001
    """Classify a source for scientific synthesis (master prompt section 19).

    Only ``eligible`` evidence may contribute to scientific conclusions:

    * ``excluded`` - retracted family: never contributes (section 20.5);
    * ``review_required`` - expression of concern / corrected / unknown / failed /
      manual review: a human decision is needed before it can be treated as
      verified evidence (section 20.4);
    * ``pending_verification`` - not yet checked against an authoritative source:
      usable only as explicitly unverified material, never as verified evidence;
    * ``eligible`` - confirmed non-retracted (``scientific_evidence_eligible``).
    """
    status = source.publication_integrity_status
    if is_retracted(status):
        return ELIGIBILITY_EXCLUDED
    if status == S.VERIFICATION_PENDING.value:
        return ELIGIBILITY_PENDING
    if is_evidence_eligible(status) and getattr(source, "scientific_evidence_eligible", False):
        return ELIGIBILITY_ELIGIBLE
    return ELIGIBILITY_REVIEW


def build_query(source) -> VerificationQuery:  # noqa: ANN001
    authors = tuple(a.strip() for a in (source.author or "").split(";") if a.strip())
    return VerificationQuery(
        doi=source.doi,
        pmid=source.pmid,
        title=source.title,
        authors=authors,
        journal=source.publisher,
        publication_date=str(source.publication_date) if source.publication_date else None,
    )


def default_providers() -> list:
    """Providers to run. External verification requires explicit authorization."""
    from app.core.config import settings

    if not getattr(settings, "PUBLICATION_INTEGRITY_EXTERNAL_VERIFICATION", False):
        return []
    from app.integrations.publication_integrity.crossref import CrossrefProvider
    from app.integrations.publication_integrity.europe_pmc import EuropePmcProvider
    from app.integrations.publication_integrity.pubmed import PubMedProvider

    return [CrossrefProvider(), EuropePmcProvider(), PubMedProvider()]


def verify_source_integrity(
    db: Session,
    *,
    source,  # noqa: ANN001
    providers: list | None = None,
    actor_user_id: UUID | None = None,
    commit: bool = True,
) -> PublicationIntegrityRecord:
    """Verify a source's publication integrity and persist the outcome."""
    if providers is None:
        providers = default_providers()
    if not providers:
        outcome = ProviderOutcome(
            provider="none",
            available=False,
            status=S.VERIFICATION_PENDING,
            notes="external_verification_not_authorized",
        )
    else:
        query = build_query(source)
        outcomes = [provider.verify(query) for provider in providers]
        outcome = aggregate(outcomes)

    record = PublicationIntegrityRecord(
        organization_id=source.organization_id,
        source_id=source.id,
        status=outcome.status.value,
        doi=source.doi,
        pmid=source.pmid,
        verification_source=outcome.provider,
        verification_timestamp=datetime.now(timezone.utc),
        matching_confidence=outcome.matching_confidence,
        supporting_evidence=outcome.supporting_evidence or {},
        retraction_notice_url=outcome.retraction_notice_url,
        retraction_reason=outcome.retraction_reason,
        retraction_date=outcome.retraction_date,
        notes=outcome.notes,
        created_by_user_id=actor_user_id,
    )
    db.add(record)
    db.flush()

    source.publication_integrity_status = outcome.status.value
    source.scientific_evidence_eligible = is_evidence_eligible(outcome.status)
    # Restricted use is granted only per section via restricted_use_decision;
    # creating a source must never auto-grant it.
    source.restricted_contextual_use = False
    source.restricted_methodological_use = False

    if commit:
        db.commit()
        db.refresh(record)
    return record


def latest_record(db: Session, *, organization_id: UUID, source_id: UUID) -> PublicationIntegrityRecord | None:
    """Most recent verification record for a source (tenant-scoped)."""
    return db.execute(
        select(PublicationIntegrityRecord)
        .where(
            PublicationIntegrityRecord.organization_id == organization_id,
            PublicationIntegrityRecord.source_id == source_id,
        )
        .order_by(PublicationIntegrityRecord.verification_timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()


def apply_restricted_use(
    db: Session,
    *,
    source,  # noqa: ANN001
    section: str | None,
    retraction_reason: str | None = None,
    actor_user_id: UUID | None = None,
    commit: bool = True,
) -> RestrictedUseDecision:
    """Evaluate and persist restricted contextual/methodological use for one section (20.6).

    The decision is per section: only non-result sections of a retracted-family
    publication may be examined, and methodology sections additionally depend on
    the documented retraction reason. Restricted use never upgrades a retracted
    publication to scientific evidence (``scientific_evidence_eligible`` stays False).
    When ``retraction_reason`` is omitted, the latest verification record's reason
    is used; an unknown reason blocks methodology use pending review.
    """
    record = latest_record(db, organization_id=source.organization_id, source_id=source.id)
    reason = retraction_reason if retraction_reason is not None else (record.retraction_reason if record else None)
    decision = restricted_use_decision(
        source.publication_integrity_status, section=section, retraction_reason=reason
    )
    old_value = {
        "restricted_contextual_use": bool(source.restricted_contextual_use),
        "restricted_methodological_use": bool(source.restricted_methodological_use),
    }
    source.restricted_contextual_use = decision.contextual_use
    source.restricted_methodological_use = decision.methodological_use
    if decision.contextual_use or decision.methodological_use:
        source.scientific_evidence_eligible = False
    record_audit_log(
        db,
        organization_id=source.organization_id,
        user_id=actor_user_id,
        action="publication_integrity.restricted_use_evaluated",
        resource_type="source",
        resource_id=source.id,
        old_value=old_value,
        new_value={
            "section": section,
            "retraction_reason": reason,
            "contextual_use": decision.contextual_use,
            "methodological_use": decision.methodological_use,
            "reason": decision.reason,
        },
    )
    if commit:
        db.commit()
    return decision
