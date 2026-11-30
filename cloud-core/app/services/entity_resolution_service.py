"""Human review decisions for KTP's near-name Entity suggestions."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entity import Entity
from app.models.entity_resolution_decision import EntityResolutionDecision
from app.models.entity_resolution_review_event import EntityResolutionReviewEvent
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.schemas.entity_resolution import EntityResolutionDecisionCreate
from app.services.audit import record_audit_log
from app.services import knowledge_reconciliation_service
from app.services.knowledge_reconciliation_service import EntityResolutionOverride


def _package_or_404(
    db: Session, *, package_id: UUID, organization_id: UUID, lock: bool = False,
) -> KnowledgeTransferRecord:
    query = select(KnowledgeTransferRecord).where(
        KnowledgeTransferRecord.id == package_id,
        KnowledgeTransferRecord.organization_id == organization_id,
    )
    if lock:
        query = query.with_for_update()
    package = db.execute(query).scalar_one_or_none()
    if package is None:
        raise HTTPException(status_code=404, detail="Package not found")
    return package


def _find_suggestion(
    package: KnowledgeTransferRecord, *, local_id: str, role: str, candidate_entity_id: UUID,
) -> tuple[str, dict]:
    for claim in (package.validation or {}).get("claims", []):
        if claim.get("local_id") != local_id:
            continue
        for reviewed_slot in claim.get("entity_resolution_suggestions", []):
            if reviewed_slot.get("role") != role:
                continue
            for suggestion in reviewed_slot.get("candidates", []):
                if suggestion.get("entity_id") == str(candidate_entity_id):
                    unknown_name = reviewed_slot.get("unknown_name")
                    if isinstance(unknown_name, str) and unknown_name.strip():
                        return unknown_name, suggestion
    raise HTTPException(status_code=422, detail="The selected Entity was not suggested for this KTP claim")


def review_entity_resolution_suggestion(
    db: Session,
    *,
    package_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID,
    payload: EntityResolutionDecisionCreate,
) -> EntityResolutionReviewEvent:
    package = _package_or_404(db, package_id=package_id, organization_id=organization_id, lock=True)
    unknown_name, suggestion = _find_suggestion(
        package,
        local_id=payload.local_id,
        role=payload.role,
        candidate_entity_id=payload.candidate_entity_id,
    )
    candidate = db.execute(select(Entity).where(
        Entity.id == payload.candidate_entity_id,
        Entity.organization_id == organization_id,
        Entity.knowledge_object_id == package.knowledge_object_id,
    )).scalar_one_or_none()
    if candidate is None:
        raise HTTPException(status_code=409, detail="The suggested Entity is no longer available in this topic")

    decision = db.execute(select(EntityResolutionDecision).where(
        EntityResolutionDecision.organization_id == organization_id,
        EntityResolutionDecision.package_id == package.id,
        EntityResolutionDecision.local_id == payload.local_id,
        EntityResolutionDecision.role == payload.role,
        EntityResolutionDecision.candidate_entity_id == candidate.id,
    )).scalar_one_or_none()
    from_decision = decision.decision if decision is not None else None
    old_value = None if decision is None else {
        "decision": decision.decision,
        "notes": decision.notes,
        "reviewer_user_id": str(decision.reviewer_user_id) if decision.reviewer_user_id else None,
    }

    if decision is None:
        decision = EntityResolutionDecision(
            organization_id=organization_id,
            package_id=package.id,
            knowledge_object_id=package.knowledge_object_id,
            local_id=payload.local_id,
            role=payload.role,
            unknown_name=unknown_name,
            candidate_entity_id=candidate.id,
            suggestion_snapshot=dict(suggestion),
            decision=payload.decision,
            notes=payload.notes,
            reviewer_user_id=actor_user_id,
        )
        db.add(decision)
    else:
        decision.unknown_name = unknown_name
        decision.suggestion_snapshot = dict(suggestion)
        decision.decision = payload.decision
        decision.notes = payload.notes
        decision.reviewer_user_id = actor_user_id
    db.flush()

    event = EntityResolutionReviewEvent(
        organization_id=organization_id,
        decision_id=decision.id,
        from_decision=from_decision,
        to_decision=payload.decision,
        actor_user_id=actor_user_id,
        notes=payload.notes,
    )
    db.add(event)
    db.flush()
    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="entity_resolution.reviewed",
        resource_type="entity_resolution_review_event",
        resource_id=event.id,
        old_value=old_value,
        new_value={
            "decision_id": str(decision.id),
            "package_id": str(package.id),
            "local_id": payload.local_id,
            "role": payload.role,
            "unknown_name": unknown_name,
            "candidate_entity_id": str(candidate.id),
            "decision": payload.decision,
            "notes": payload.notes,
        },
    )
    db.commit()
    db.refresh(event)
    return event


def list_entity_resolution_decisions(
    db: Session, *, package_id: UUID, organization_id: UUID, limit: int, offset: int,
) -> tuple[list[EntityResolutionDecision], int]:
    _package_or_404(db, package_id=package_id, organization_id=organization_id)
    query = select(EntityResolutionDecision).where(
        EntityResolutionDecision.package_id == package_id,
        EntityResolutionDecision.organization_id == organization_id,
    )
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.execute(
        query.order_by(EntityResolutionDecision.updated_at.desc(), EntityResolutionDecision.id.desc())
        .limit(limit).offset(offset)
    ).scalars().all()
    return list(rows), total


def list_entity_resolution_review_events(
    db: Session, *, package_id: UUID, organization_id: UUID, limit: int, offset: int,
) -> tuple[list[EntityResolutionReviewEvent], int]:
    _package_or_404(db, package_id=package_id, organization_id=organization_id)
    query = (
        select(EntityResolutionReviewEvent)
        .join(EntityResolutionDecision, EntityResolutionDecision.id == EntityResolutionReviewEvent.decision_id)
        .where(
            EntityResolutionReviewEvent.organization_id == organization_id,
            EntityResolutionDecision.organization_id == organization_id,
            EntityResolutionDecision.package_id == package_id,
        )
    )
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.execute(
        query.order_by(EntityResolutionReviewEvent.created_at.desc(), EntityResolutionReviewEvent.id.desc())
        .limit(limit).offset(offset)
    ).scalars().all()
    return list(rows), total


def apply_confirmed_entity_resolutions(
    db: Session,
    *,
    package_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID,
    decision_ids: list[UUID],
) -> KnowledgeTransferRecord:
    package = _package_or_404(db, package_id=package_id, organization_id=organization_id, lock=True)
    decisions = db.execute(select(EntityResolutionDecision).where(
        EntityResolutionDecision.organization_id == organization_id,
        EntityResolutionDecision.package_id == package.id,
        EntityResolutionDecision.id.in_(decision_ids),
        EntityResolutionDecision.decision == "confirmed_match",
    ).with_for_update()).scalars().all()
    if len(decisions) != len(decision_ids):
        raise HTTPException(status_code=409, detail="Every applied decision must be confirmed and belong to this package")

    overrides: dict[tuple[str, str], EntityResolutionOverride] = {}
    slot_targets: dict[tuple[str, str], UUID] = {}
    for decision in decisions:
        slot = (decision.local_id, decision.role)
        existing_target = slot_targets.get(slot)
        if existing_target is not None and existing_target != decision.candidate_entity_id:
            raise HTTPException(status_code=409, detail="Only one candidate may be confirmed for a claim endpoint")
        slot_targets[slot] = decision.candidate_entity_id

        candidate = db.execute(select(Entity).where(
            Entity.id == decision.candidate_entity_id,
            Entity.organization_id == organization_id,
            Entity.knowledge_object_id == package.knowledge_object_id,
        ).with_for_update()).scalar_one_or_none()
        if candidate is None:
            raise HTTPException(status_code=409, detail="Confirmed candidate is no longer available in this topic")
        original_entity_id = candidate.id
        visited: set[UUID] = set()
        while getattr(candidate, "merged_into_entity_id", None) is not None:
            if candidate.id in visited:
                raise HTTPException(status_code=409, detail="Entity merge redirect cycle detected")
            visited.add(candidate.id)
            candidate = db.execute(select(Entity).where(
                Entity.id == candidate.merged_into_entity_id,
                Entity.organization_id == organization_id,
                Entity.knowledge_object_id == package.knowledge_object_id,
            ).with_for_update()).scalar_one_or_none()
            if candidate is None:
                raise HTTPException(status_code=409, detail="Entity merge target is unavailable")

        overrides[slot] = EntityResolutionOverride(
            decision_id=decision.id,
            original_entity_id=original_entity_id,
            resolved_entity_id=candidate.id,
            unknown_name=decision.unknown_name,
        )

    names = knowledge_reconciliation_service._entities(db, organization_id, package.knowledge_object_id)
    for override in overrides.values():
        current = names.get(knowledge_reconciliation_service._norm(override.unknown_name))
        if current is not None and current.id != override.resolved_entity_id:
            raise HTTPException(status_code=409, detail="The KTP name now resolves to a different active Entity")

    return knowledge_reconciliation_service.ingest(
        db,
        organization_id=organization_id,
        knowledge_object_id=package.knowledge_object_id,
        raw=package.raw,
        submitted_by=f"user:{actor_user_id}",
        actor_user_id=actor_user_id,
        reprocessed_from_id=package.id,
        entity_resolution_overrides=overrides,
    )
