"""
Conflict intelligence (ADR-110, §21).

When two reviewed findings disagree about the same claim the system records the disagreement as an object
with the comparison a person needs, and never chooses a side on its own. Resolving or declaring a conflict
unresolvable requires a written reason (enforced by the database too).
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.evidence import Evidence
from app.models.evidence_conflict import COMPARISON_FIELDS, CONFLICT_STATES, EvidenceConflict
from app.models.enums import EvidenceStatus, GapPriority, GapRecommendedAction, GapStatus, GapType
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object import KnowledgeObject
from app.models.source import Source
from app.services.audit import record_audit_log
from app.services import knowledge_graph_version_service

OPEN_STATES = ("unreviewed", "under_review", "partially_resolved")


def _evidence_owned_by_user(evidence_id, *, organization_id: UUID, user_id: UUID):
    return exists(
        select(1).select_from(Evidence).join(Source, Source.id == Evidence.source_id).where(
            Evidence.id == evidence_id,
            Evidence.organization_id == organization_id,
            Source.organization_id == organization_id,
            Source.owner_user_id == user_id,
        )
    )


def _scope_conflict_query(stmt, *, organization_id: UUID, user_id: UUID | None):
    """Public conflict reads are private to the owning Knowledge Object and its sources."""
    if user_id is None:
        return stmt
    return (
        stmt.join(Claim, Claim.id == EvidenceConflict.claim_id)
        .join(KnowledgeObject, KnowledgeObject.id == EvidenceConflict.knowledge_object_id)
        .where(
            Claim.organization_id == organization_id,
            Claim.knowledge_object_id == EvidenceConflict.knowledge_object_id,
            KnowledgeObject.organization_id == organization_id,
            KnowledgeObject.owner_user_id == user_id,
            _evidence_owned_by_user(
                EvidenceConflict.supporting_evidence_id, organization_id=organization_id, user_id=user_id
            ),
            _evidence_owned_by_user(
                EvidenceConflict.contradicting_evidence_id, organization_id=organization_id, user_id=user_id
            ),
        )
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _compare(db: Session, a: Evidence, b: Evidence) -> dict:
    """The side-by-side a reviewer needs. Only facts that are recorded; nothing is inferred."""
    def side(e: Evidence) -> dict:
        src = db.get(Source, e.source_id)
        return {"evidence_id": str(e.id), "population": e.population, "sample_size": e.sample_size,
                "study_design": e.study_type, "directness": e.directness.value, "route": e.evidence_route,
                "about": e.evidence_about, "basis": e.basis,
                "extraction_confidence": float(e.extraction_confidence) if e.extraction_confidence is not None else None,
                "evidence_strength": e.evidence_strength.value,
                "source_title": src.title if src else None,
                "publication_date": src.publication_date.isoformat() if src and src.publication_date else None,
                "full_text_read": bool(src and src.full_text_accessed)}
    sa, sb = side(a), side(b)
    differs = sorted(k for k in ("population", "sample_size", "study_design", "directness", "route",
                                 "publication_date") if sa.get(k) != sb.get(k))
    unknown = sorted(k for k in COMPARISON_FIELDS if sa.get(k) is None and sb.get(k) is None)
    return {"supporting": sa, "contradicting": sb, "differs_on": differs, "not_recorded": unknown}


def _gap_state(status: str) -> tuple[GapStatus, GapRecommendedAction]:
    if status == "resolved":
        return GapStatus.RESOLVED, GapRecommendedAction.RESOLVE_CONFLICT
    if status == "unresolvable":
        return GapStatus.IN_PROGRESS, GapRecommendedAction.WAIT_FOR_NEW_EVIDENCE
    if status in ("under_review", "partially_resolved"):
        return GapStatus.IN_PROGRESS, GapRecommendedAction.RESOLVE_CONFLICT
    return GapStatus.OPEN, GapRecommendedAction.COMPARE_EVIDENCE


def _sync_conflict_gap(
    db: Session, *, conflict: EvidenceConflict, actor_user_id: UUID | None,
) -> tuple[KnowledgeGap | None, dict | None, dict | None]:
    """Keep one owner-scoped, actionable gap synchronized with this conflict."""
    if conflict.knowledge_object_id is None:
        return None, None, None
    knowledge_object = db.scalar(select(KnowledgeObject).where(
        KnowledgeObject.id == conflict.knowledge_object_id,
        KnowledgeObject.organization_id == conflict.organization_id,
    ))
    if knowledge_object is None:
        return None, None, None
    owner_user_id = knowledge_object.owner_user_id
    privacy_state = "private" if owner_user_id is not None else "shared"
    gap = db.scalar(select(KnowledgeGap).where(
        KnowledgeGap.source_evidence_conflict_id == conflict.id,
        KnowledgeGap.organization_id == conflict.organization_id,
    ).with_for_update())
    before = knowledge_graph_version_service.snapshot_gap(gap)
    state, action = _gap_state(conflict.status)
    if gap is None:
        gap = KnowledgeGap(
            organization_id=conflict.organization_id,
            privacy_state=privacy_state,
            owner_user_id=owner_user_id,
            knowledge_object_id=conflict.knowledge_object_id,
            source_evidence_conflict_id=conflict.id,
            gap_type=GapType.CONFLICT_GAP,
            description=(f"Conflicting reviewed evidence needs comparison for claim {conflict.claim_id}."),
            priority=GapPriority.HIGH,
            status=state,
            recommended_action=action,
        )
        db.add(gap)
        db.flush()
        record_audit_log(
            db, organization_id=conflict.organization_id, user_id=actor_user_id,
            action="knowledge_gap.conflict_linked", resource_type="knowledge_gap", resource_id=gap.id,
            new_value={"source_evidence_conflict_id": str(conflict.id), "status": state.value,
                       "privacy_state": privacy_state, "owner_user_id": str(owner_user_id) if owner_user_id else None},
        )
    else:
        changed = (
            gap.status != state or gap.recommended_action != action
            or gap.privacy_state != privacy_state or gap.owner_user_id != owner_user_id
        )
        if changed:
            old_value = {
                "status": gap.status.value,
                "recommended_action": gap.recommended_action.value if gap.recommended_action else None,
                "privacy_state": gap.privacy_state,
                "owner_user_id": str(gap.owner_user_id) if gap.owner_user_id else None,
            }
            gap.status = state
            gap.recommended_action = action
            gap.privacy_state = privacy_state
            gap.owner_user_id = owner_user_id
            db.flush()
            record_audit_log(
                db, organization_id=conflict.organization_id, user_id=actor_user_id,
                action="knowledge_gap.conflict_state_synced", resource_type="knowledge_gap", resource_id=gap.id,
                old_value=old_value,
                new_value={"status": state.value, "recommended_action": action.value,
                           "privacy_state": privacy_state, "owner_user_id": str(owner_user_id) if owner_user_id else None},
            )
    return gap, before, knowledge_graph_version_service.snapshot_gap(gap)


def detect(
    db: Session, *, organization_id: UUID, claim_id: UUID,
    actor_user_id: UUID | None = None, user_id: UUID | None = None, commit: bool = True,
) -> list[EvidenceConflict]:
    """Create conflicts only from verified, human-reviewed support/contradiction pairs."""
    claim_query = select(Claim).where(Claim.id == claim_id, Claim.organization_id == organization_id)
    if user_id is not None:
        claim_query = claim_query.join(
            KnowledgeObject, KnowledgeObject.id == Claim.knowledge_object_id
        ).where(
            KnowledgeObject.organization_id == organization_id,
            KnowledgeObject.owner_user_id == user_id,
        )
    claim = db.execute(claim_query.with_for_update()).scalar_one_or_none()
    if claim is None:
        raise HTTPException(404, "Claim not found.")
    links_query = (
        select(ClaimEvidence)
        .join(Evidence, Evidence.id == ClaimEvidence.evidence_id)
        .join(Source, Source.id == Evidence.source_id)
        .where(
            ClaimEvidence.claim_id == claim_id,
            ClaimEvidence.organization_id == organization_id,
            Evidence.organization_id == organization_id,
            Source.organization_id == organization_id,
            Evidence.status == EvidenceStatus.VERIFIED,
            Evidence.human_reviewed.is_(True),
        )
    )
    if user_id is not None:
        links_query = links_query.where(Source.owner_user_id == user_id)
    links = db.execute(links_query).scalars().all()
    rel = lambda l: str(getattr(l.relation, "value", l.relation))  # noqa: E731
    supports = [l.evidence_id for l in links if rel(l) == "supports"]
    against = [l.evidence_id for l in links if rel(l) == "contradicts"]
    made = []
    changes = []
    gap_changes = []
    for s in supports:
        for c in against:
            exists = db.execute(select(EvidenceConflict).where(
                EvidenceConflict.organization_id == organization_id, EvidenceConflict.claim_id == claim_id,
                EvidenceConflict.supporting_evidence_id == s, EvidenceConflict.contradicting_evidence_id == c)).scalar_one_or_none()
            conflict = exists
            if conflict is None:
                ea, eb = db.get(Evidence, s), db.get(Evidence, c)
                conflict = EvidenceConflict(organization_id=organization_id, claim_id=claim_id,
                                            knowledge_object_id=claim.knowledge_object_id, supporting_evidence_id=s,
                                            contradicting_evidence_id=c, status="unreviewed", comparison=_compare(db, ea, eb))
                db.add(conflict)
                db.flush()
                made.append(conflict)
                changes.append(knowledge_graph_version_service.change(
                    "evidence_conflict", conflict.id, None, knowledge_graph_version_service.snapshot_conflict(conflict),
                ))
        # Existing rows are also repaired into the one-to-one gap link if a previous version
        # created them before conflict-gap synchronization existed.
            gap, before, after = _sync_conflict_gap(db, conflict=conflict, actor_user_id=actor_user_id)
            if gap is not None:
                item = knowledge_graph_version_service.change("knowledge_gap", gap.id, before, after)
                if item:
                    gap_changes.append(item)
    changes.extend(gap_changes)
    knowledge_graph_version_service.record_graph_revision(
        db, organization_id=organization_id, knowledge_object_ids={claim.knowledge_object_id},
        actor_user_id=actor_user_id, change_summary="Evidence conflicts and linked knowledge gaps updated",
        changes=changes,
    )
    if commit:
        db.commit()
    return made


def out(c: EvidenceConflict) -> dict:
    return {"id": str(c.id), "claim_id": str(c.claim_id), "status": c.status,
            "knowledge_object_id": str(c.knowledge_object_id) if c.knowledge_object_id else None,
            "supporting_evidence_id": str(c.supporting_evidence_id),
            "contradicting_evidence_id": str(c.contradicting_evidence_id),
            "comparison": c.comparison, "resolution_note": c.resolution_note,
            "reviewed_at": c.reviewed_at, "created_at": c.created_at,
            "note": "Both findings stay on the record. The system does not choose between them."}


def get_conflict(
    db: Session, *, organization_id: UUID, conflict_id: UUID, user_id: UUID | None = None,
) -> EvidenceConflict:
    stmt = _scope_conflict_query(
        select(EvidenceConflict).where(
            EvidenceConflict.id == conflict_id,
            EvidenceConflict.organization_id == organization_id,
        ),
        organization_id=organization_id, user_id=user_id,
    )
    conflict = db.scalar(stmt)
    if conflict is None:
        raise HTTPException(404, "Conflict not found.")
    return conflict


def review(db: Session, *, organization_id: UUID, conflict_id: UUID, status: str, note: str | None,
           actor_user_id: UUID, user_id: UUID | None = None, commit: bool = True) -> dict:
    if status not in CONFLICT_STATES:
        raise HTTPException(422, f"status must be one of: {', '.join(CONFLICT_STATES)}")
    stmt = _scope_conflict_query(
        select(EvidenceConflict).where(
            EvidenceConflict.id == conflict_id,
            EvidenceConflict.organization_id == organization_id,
        ),
        organization_id=organization_id, user_id=user_id,
    )
    c = db.execute(stmt.with_for_update()).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, "Conflict not found.")
    if status in ("resolved", "unresolvable", "partially_resolved") and not (note or "").strip():
        raise HTTPException(422, "Say why — a resolution needs a written reason.")
    before_conflict = knowledge_graph_version_service.snapshot_conflict(c)
    c.status = status
    c.resolution_note = (note or "").strip() or None
    c.reviewed_by_user_id = actor_user_id
    c.reviewed_at = _now()
    record_audit_log(db, organization_id=organization_id, user_id=actor_user_id, action="evidence_conflict.reviewed",
                     resource_type="evidence_conflict", resource_id=c.id, new_value={"status": status})
    gap, before_gap, after_gap = _sync_conflict_gap(db, conflict=c, actor_user_id=actor_user_id)
    changes = [knowledge_graph_version_service.change(
        "evidence_conflict", c.id, before_conflict, knowledge_graph_version_service.snapshot_conflict(c),
    )]
    if gap is not None:
        changes.append(knowledge_graph_version_service.change("knowledge_gap", gap.id, before_gap, after_gap))
    knowledge_graph_version_service.record_graph_revision(
        db, organization_id=organization_id, knowledge_object_ids={c.knowledge_object_id} if c.knowledge_object_id else set(),
        actor_user_id=actor_user_id, change_summary="Evidence conflict review updated", changes=changes,
    )
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(c)
    return out(c)


def list_conflicts(db: Session, *, organization_id: UUID, status: str | None, claim_id: UUID | None,
                   knowledge_object_id: UUID | None, limit: int, offset: int, sort=None,
                   user_id: UUID | None = None) -> tuple[int, list[EvidenceConflict]]:
    from sqlalchemy import func

    from app.schemas.common import SortDirection, apply_sort

    stmt = _scope_conflict_query(
        select(EvidenceConflict).where(EvidenceConflict.organization_id == organization_id),
        organization_id=organization_id, user_id=user_id,
    )
    if status:
        stmt = stmt.where(EvidenceConflict.status == status)
    if claim_id:
        stmt = stmt.where(EvidenceConflict.claim_id == claim_id)
    if knowledge_object_id:
        stmt = stmt.where(EvidenceConflict.knowledge_object_id == knowledge_object_id)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    stmt = apply_sort(stmt, EvidenceConflict, sort, default_field="created_at", default_dir=SortDirection.DESC)
    rows = db.execute(stmt.limit(limit).offset(offset)).scalars().all()
    return total, rows
