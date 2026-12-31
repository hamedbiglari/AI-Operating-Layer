"""Scientific synthesis protocols and PRISMA records (master prompt section 19).

A review protocol is the auditable record of how a scientific synthesis was scoped:
search strategy, inclusion/exclusion criteria, screening decisions, duplicate handling
and retraction-related exclusions. PRISMA counts are computed from the live knowledge
base and the recorded screening decisions — never accepted from a client and never
fabricated. Only scientifically eligible evidence counts towards studies_included.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.evidence import Evidence
from app.models.knowledge_object import KnowledgeObject
from app.models.source import Source
from app.models.synthesis import (
    SCREENING_DECISIONS,
    SCREENING_STAGES,
    SYSTEMATIC_SYNTHESIS_METHODS,
    SYNTHESIS_METHODS,
    SynthesisReviewProtocol,
    SynthesisRun,
)
from app.services.publication_integrity_service import (
    ELIGIBILITY_ELIGIBLE,
    ELIGIBILITY_EXCLUDED,
    ELIGIBILITY_PENDING,
    ELIGIBILITY_REVIEW,
    synthesis_eligibility,
)

METHOD_LABELS = {
    "narrative_review": {"en": "Narrative review", "fa": "مرور روایتی"},
    "systematic_review": {"en": "Systematic review", "fa": "مرور نظام‌مند"},
    "umbrella_review": {"en": "Umbrella review", "fa": "مرور چتری"},
    "meta_analysis": {"en": "Meta-analysis", "fa": "فراتحلیل"},
    "other": {"en": "Other scientifically justified method", "fa": "روش دیگر با توجیه علمی"},
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _norm_doi(doi: str | None) -> str | None:
    return doi.strip().lower() if doi and doi.strip() else None


def _norm_title(title: str | None) -> str | None:
    return re.sub(r"\s+", " ", title.strip().lower()) if title and title.strip() else None


def sources_in_scope(db: Session, *, organization_id: UUID, knowledge_object_id: UUID) -> list[Source]:
    """Distinct sources that have evidence linked to claims of this knowledge object."""
    # Source has plain-JSON columns, so SELECT DISTINCT over Source fails in Postgres;
    # select the distinct source ids first and then load the rows.
    ids = (
        select(Evidence.source_id)
        .join(ClaimEvidence, ClaimEvidence.evidence_id == Evidence.id)
        .join(Claim, Claim.id == ClaimEvidence.claim_id)
        .where(
            Evidence.organization_id == organization_id,
            ClaimEvidence.organization_id == organization_id,
            Claim.organization_id == organization_id,
            Claim.knowledge_object_id == knowledge_object_id,
        )
        .distinct()
    )
    stmt = select(Source).where(Source.organization_id == organization_id, Source.id.in_(ids))
    return list(db.execute(stmt).scalars().all())


def _duplicate_groups(sources: list[Source]) -> dict[str, list[str]]:
    """Group sources that share a DOI, PMID or normalised title (duplicate handling)."""
    seen: dict[str, list[str]] = {}
    for s in sources:
        key = None
        if _norm_doi(s.doi):
            key = "doi:" + _norm_doi(s.doi)
        elif getattr(s, "pmid", None):
            key = "pmid:" + str(s.pmid).strip()
        elif _norm_title(s.title):
            key = "title:" + _norm_title(s.title)
        if key is None:
            continue
        seen.setdefault(key, []).append(str(s.id))
    return {k: v for k, v in seen.items() if len(v) > 1}


def compute_prisma(db: Session, *, organization_id: UUID, knowledge_object_id: UUID,
                   screening_decisions: list | None = None) -> dict:
    """PRISMA-style counts derived from the live knowledge base (section 19).

    Nothing here is accepted from the client: records come from the sources actually
    linked to the knowledge object; exclusions come from publication integrity and the
    recorded screening decisions; studies_included counts only eligible, included sources.
    """
    sources = sources_in_scope(db, organization_id=organization_id, knowledge_object_id=knowledge_object_id)
    groups = _duplicate_groups(sources)
    by_id = {str(s.id): s for s in sources}
    rank = {ELIGIBILITY_ELIGIBLE: 0, ELIGIBILITY_PENDING: 1, ELIGIBILITY_REVIEW: 2, ELIGIBILITY_EXCLUDED: 3}
    duplicate_ids: set[str] = set()
    for ids in groups.values():
        ordered = sorted(ids, key=lambda sid: (rank.get(synthesis_eligibility(by_id[sid]), 9), sid))
        duplicate_ids.update(ordered[1:])
    unique = [s for s in sources if str(s.id) not in duplicate_ids]

    excluded_retracted: list[str] = []
    review_required: list[str] = []
    pending: list[str] = []
    eligible: list[str] = []
    for s in unique:
        eligibility = synthesis_eligibility(s)
        if eligibility == ELIGIBILITY_EXCLUDED:
            excluded_retracted.append(str(s.id))
        elif eligibility == ELIGIBILITY_REVIEW:
            review_required.append(str(s.id))
        elif eligibility == ELIGIBILITY_PENDING:
            pending.append(str(s.id))
        else:
            eligible.append(str(s.id))

    decisions = list(screening_decisions or [])
    eligible_set = set(eligible)
    screened_out = {
        str(d.get("source_id")) for d in decisions
        if d.get("decision") == "exclude" and str(d.get("source_id")) in eligible_set
    }
    included = sorted(eligible_set - screened_out)
    records_screened = len(unique)
    records_excluded = len(excluded_retracted) + len(review_required) + len(screened_out)
    return {
        "generated_from": "live_knowledge_base",
        "generated_at": _now().isoformat(),
        "records_identified": len(sources),
        "duplicates_removed": len(duplicate_ids),
        "duplicate_groups": groups,
        "records_screened": records_screened,
        "records_excluded": records_excluded,
        "excluded_retracted": len(excluded_retracted),
        "excluded_review_required": len(review_required),
        "excluded_by_screening": len(screened_out),
        "pending_verification": len(pending),
        "studies_included": len(included),
        "included_source_ids": included,
        "exclusion_reasons": {
            "retracted": len(excluded_retracted),
            "review_required": len(review_required),
            "screening_excluded": len(screened_out),
            "pending_verification": len(pending),
        },
        "screening_decisions_recorded": len(decisions),
    }


def retraction_exclusions(db: Session, *, organization_id: UUID, knowledge_object_id: UUID) -> list[dict]:
    """The retracted / review-required sources excluded from this review (section 19 PRISMA record)."""
    out: list[dict] = []
    for s in sources_in_scope(db, organization_id=organization_id, knowledge_object_id=knowledge_object_id):
        eligibility = synthesis_eligibility(s)
        if eligibility in (ELIGIBILITY_EXCLUDED, ELIGIBILITY_REVIEW):
            out.append({
                "source_id": str(s.id),
                "title": s.title,
                "publication_integrity_status": s.publication_integrity_status,
                "reason": "retracted" if eligibility == ELIGIBILITY_EXCLUDED else "review_required",
            })
    return out


def create_protocol(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    method: str,
    knowledge_object_id: UUID | None = None,
    synthesis_run_id: UUID | None = None,
    title: str | None = None,
    search_strategy: dict | None = None,
    inclusion_criteria: list | None = None,
    exclusion_criteria: list | None = None,
    duplicate_handling: dict | None = None,
    statistical_method: str | None = None,
    notes: str | None = None,
) -> SynthesisReviewProtocol:
    if method not in SYNTHESIS_METHODS:
        raise HTTPException(422, {"code": "unknown_synthesis_method",
                                  "message": f"Unknown synthesis method '{method}'. Supported: "
                                             f"{', '.join(SYNTHESIS_METHODS)}."})
    if knowledge_object_id is not None:
        ko = db.execute(select(KnowledgeObject).where(
            KnowledgeObject.id == knowledge_object_id,
            KnowledgeObject.organization_id == organization_id)).scalar_one_or_none()
        if ko is None:
            raise HTTPException(404, "Knowledge object not found.")
    if synthesis_run_id is not None:
        run = db.execute(select(SynthesisRun).where(
            SynthesisRun.id == synthesis_run_id,
            SynthesisRun.organization_id == organization_id)).scalar_one_or_none()
        if run is None:
            raise HTTPException(404, "Synthesis run not found.")

    search_strategy = search_strategy or {}
    inclusion_criteria = [str(c).strip() for c in (inclusion_criteria or []) if str(c).strip()]
    exclusion_criteria = [str(c).strip() for c in (exclusion_criteria or []) if str(c).strip()]
    if method in SYSTEMATIC_SYNTHESIS_METHODS:
        missing = [name for name, value in (
            ("search_strategy", search_strategy),
            ("inclusion_criteria", inclusion_criteria),
            ("exclusion_criteria", exclusion_criteria),
        ) if not value]
        if missing:
            raise HTTPException(422, {
                "code": "incomplete_systematic_protocol",
                "message": f"A {method} requires a documented protocol; missing: {', '.join(missing)}.",
            })
    if method == "meta_analysis" and not (statistical_method or "").strip():
        raise HTTPException(422, {
            "code": "meta_analysis_requires_statistical_method",
            "message": "A meta-analysis requires a validated statistical_method (section 19).",
        })

    if knowledge_object_id is not None:
        prisma = compute_prisma(db, organization_id=organization_id, knowledge_object_id=knowledge_object_id)
        exclusions = retraction_exclusions(db, organization_id=organization_id,
                                           knowledge_object_id=knowledge_object_id)
    else:
        prisma = {"generated_from": "no_knowledge_object_scope", "generated_at": _now().isoformat()}
        exclusions = []

    protocol = SynthesisReviewProtocol(
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
        synthesis_run_id=synthesis_run_id,
        method=method,
        title=title,
        search_strategy=search_strategy,
        inclusion_criteria=inclusion_criteria,
        exclusion_criteria=exclusion_criteria,
        duplicate_handling=duplicate_handling or {},
        screening_decisions=[],
        retraction_exclusions=exclusions,
        prisma=prisma,
        statistical_method=statistical_method,
        notes=notes,
        created_by_user_id=user_id,
    )
    db.add(protocol)
    db.commit()
    db.refresh(protocol)
    return protocol


def record_screening_decision(
    db: Session,
    *,
    protocol: SynthesisReviewProtocol,
    source_id: UUID,
    decision: str,
    reason: str | None = None,
    stage: str = "title_abstract",
    user_id: UUID | None = None,
) -> SynthesisReviewProtocol:
    if decision not in SCREENING_DECISIONS:
        raise HTTPException(422, {"code": "unknown_screening_decision",
                                  "message": f"decision must be one of: {', '.join(SCREENING_DECISIONS)}."})
    if stage not in SCREENING_STAGES:
        raise HTTPException(422, {"code": "unknown_screening_stage",
                                  "message": f"stage must be one of: {', '.join(SCREENING_STAGES)}."})
    if decision == "exclude" and not (reason or "").strip():
        raise HTTPException(422, {"code": "exclusion_requires_reason",
                                  "message": "An exclusion screening decision requires a reason."})
    source = db.execute(select(Source).where(
        Source.id == source_id, Source.organization_id == protocol.organization_id)).scalar_one_or_none()
    if source is None:
        raise HTTPException(404, "Source not found.")
    decisions = list(protocol.screening_decisions or [])
    decisions.append({
        "source_id": str(source.id),
        "decision": decision,
        "reason": reason,
        "stage": stage,
        "recorded_by_user_id": str(user_id) if user_id else None,
        "recorded_at": _now().isoformat(),
    })
    protocol.screening_decisions = decisions
    if protocol.knowledge_object_id is not None:
        protocol.prisma = compute_prisma(
            db, organization_id=protocol.organization_id,
            knowledge_object_id=protocol.knowledge_object_id, screening_decisions=decisions)
    db.commit()
    db.refresh(protocol)
    return protocol


def protocol_out(p: SynthesisReviewProtocol) -> dict:
    return {
        "id": str(p.id),
        "knowledge_object_id": str(p.knowledge_object_id) if p.knowledge_object_id else None,
        "synthesis_run_id": str(p.synthesis_run_id) if p.synthesis_run_id else None,
        "method": p.method,
        "method_label": METHOD_LABELS.get(p.method, {"en": p.method, "fa": p.method}),
        "title": p.title,
        "search_strategy": p.search_strategy or {},
        "inclusion_criteria": p.inclusion_criteria or [],
        "exclusion_criteria": p.exclusion_criteria or [],
        "duplicate_handling": p.duplicate_handling or {},
        "screening_decisions": p.screening_decisions or [],
        "retraction_exclusions": p.retraction_exclusions or [],
        "prisma": p.prisma or {},
        "statistical_method": p.statistical_method,
        "notes": p.notes,
        "created_by_user_id": str(p.created_by_user_id) if p.created_by_user_id else None,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }
