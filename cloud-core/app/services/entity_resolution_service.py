"""Human review decisions for KTP Entity suggestions and unmatched names."""

import json
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entity import Entity
from app.models.entity_resolution_decision import EntityResolutionDecision
from app.models.entity_resolution_review_event import EntityResolutionReviewEvent
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.schemas.entity_resolution import EntityResolutionDecisionCreate, EntityResolutionNewEntityCreate
from app.schemas.knowledge_transfer import KnowledgeTransferPackage
from app.services.audit import record_audit_log
from app.services import entity_service, knowledge_reconciliation_service
from app.services.knowledge_reconciliation_service import EntityResolutionOverride, _FENCE
from app.services.knowledge_service import get_knowledge_object_or_404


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



def _parse_package(package: KnowledgeTransferRecord) -> KnowledgeTransferPackage:
    try:
        return KnowledgeTransferPackage.model_validate(json.loads(_FENCE.sub("", package.raw)))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=409, detail="The saved KTP package can no longer be parsed for entity review") from exc


def _slot_suggestions(package: KnowledgeTransferRecord, *, local_id: str, role: str) -> list[dict]:
    rows = [
        item for item in (package.validation or {}).get("claims", [])
        if item.get("local_id") == local_id
    ]
    if len(rows) != 1:
        raise HTTPException(status_code=409, detail="The KTP local_id is missing or ambiguous")
    return [
        slot for slot in rows[0].get("entity_resolution_suggestions", [])
        if slot.get("role") == role and slot.get("candidates")
    ]


def _resolution_candidates(db: Session, *, package: KnowledgeTransferRecord) -> list[dict]:
    ktp = _parse_package(package)
    unresolved = {
        knowledge_reconciliation_service._norm(name)
        for name in (package.reconciliation or {}).get("entity_candidates", [])
        if isinstance(name, str) and name.strip()
    }
    names = knowledge_reconciliation_service._entities(
        db, package.organization_id, package.knowledge_object_id,
    )
    known_entities = list({entity.id: entity for entity in names.values()}.values())
    local_id_counts: dict[str, int] = {}
    for claim in ktp.claims:
        local_id_counts[claim.local_id] = local_id_counts.get(claim.local_id, 0) + 1

    items: list[dict] = []
    for claim in ktp.claims:
        for role, unknown_name in (("subject", claim.subject), ("object_entity", claim.object_entity)):
            if not unknown_name or knowledge_reconciliation_service._norm(unknown_name) not in unresolved:
                continue
            ambiguous_local_id = local_id_counts.get(claim.local_id, 0) != 1
            if not ambiguous_local_id and _slot_suggestions(package, local_id=claim.local_id, role=role):
                continue
            reason = "ambiguous_local_id" if ambiguous_local_id else None
            if reason is None and names.get(knowledge_reconciliation_service._norm(unknown_name)) is not None:
                reason = "exact_entity_exists"
            elif reason is None and knowledge_reconciliation_service._entity_resolution_suggestions(unknown_name, known_entities):
                reason = "similar_entity_exists"
            items.append({
                "local_id": claim.local_id,
                "role": role,
                "unknown_name": unknown_name,
                "can_create": reason is None,
                "reason": reason,
            })
    return items


def list_unmatched_entity_candidates(
    db: Session, *, package_id: UUID, organization_id: UUID,
) -> list[dict]:
    package = _package_or_404(db, package_id=package_id, organization_id=organization_id)
    return _resolution_candidates(db, package=package)


def create_entity_from_unmatched_candidate(
    db: Session,
    *,
    package_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID,
    payload: EntityResolutionNewEntityCreate,
) -> tuple[Entity, EntityResolutionDecision, EntityResolutionReviewEvent, KnowledgeTransferRecord]:
    package = _package_or_404(db, package_id=package_id, organization_id=organization_id, lock=True)
    knowledge_object = get_knowledge_object_or_404(
        db, object_id=package.knowledge_object_id, organization_id=organization_id, user_id=actor_user_id,
    )
    db.execute(select(KnowledgeObject.id).where(
        KnowledgeObject.id == package.knowledge_object_id,
        KnowledgeObject.organization_id == organization_id,
    ).with_for_update()).scalar_one()
    ktp = _parse_package(package)
    matching_claims = [claim for claim in ktp.claims if claim.local_id == payload.local_id]
    if len(matching_claims) != 1:
        raise HTTPException(status_code=409, detail="The KTP local_id is missing or ambiguous")
    claim = matching_claims[0]
    unknown_name = claim.subject if payload.role == "subject" else claim.object_entity
    if not isinstance(unknown_name, str) or not unknown_name.strip():
        raise HTTPException(status_code=422, detail="The selected KTP claim endpoint is not an Entity name")
    normalized_name = knowledge_reconciliation_service._norm(unknown_name)
    unresolved = {
        knowledge_reconciliation_service._norm(name)
        for name in (package.reconciliation or {}).get("entity_candidates", [])
        if isinstance(name, str) and name.strip()
    }
    if normalized_name not in unresolved:
        raise HTTPException(status_code=409, detail="This Entity name is not an unmatched candidate in the saved package")
    if _slot_suggestions(package, local_id=payload.local_id, role=payload.role):
        raise HTTPException(status_code=409, detail="A similar Entity was suggested for this claim; review the suggested matches instead")

    prior = db.execute(select(EntityResolutionDecision).where(
        EntityResolutionDecision.organization_id == organization_id,
        EntityResolutionDecision.package_id == package.id,
        EntityResolutionDecision.local_id == payload.local_id,
        EntityResolutionDecision.role == payload.role,
    ).order_by(EntityResolutionDecision.created_at.desc())).scalars().all()
    decision = next((
        row for row in prior
        if row.suggestion_snapshot.get("match_reason") == "human_created_new_entity"
        and knowledge_reconciliation_service._norm(row.unknown_name) == normalized_name
        and row.decision == "confirmed_match"
    ), None)

    names = knowledge_reconciliation_service._entities(db, organization_id, package.knowledge_object_id)
    if decision is not None:
        entity = db.execute(select(Entity).where(
            Entity.id == decision.candidate_entity_id,
            Entity.organization_id == organization_id,
            Entity.knowledge_object_id == package.knowledge_object_id,
            Entity.merged_into_entity_id.is_(None),
        )).scalar_one_or_none()
        if entity is None:
            raise HTTPException(status_code=409, detail="The previously created Entity is no longer active")
        event = db.execute(select(EntityResolutionReviewEvent).where(
            EntityResolutionReviewEvent.organization_id == organization_id,
            EntityResolutionReviewEvent.decision_id == decision.id,
        ).order_by(EntityResolutionReviewEvent.created_at.desc())).scalars().first()
        if event is None:
            raise HTTPException(status_code=409, detail="The saved Entity review history is incomplete")
    else:
        if names.get(normalized_name) is not None:
            raise HTTPException(status_code=409, detail="An exact Entity now exists; refresh the package before resolving it")
        known_entities = list({entity.id: entity for entity in names.values()}.values())
        if knowledge_reconciliation_service._entity_resolution_suggestions(unknown_name, known_entities):
            raise HTTPException(status_code=409, detail="A similar Entity now exists; refresh the package and review its suggestions")
        if prior:
            raise HTTPException(status_code=409, detail="This claim endpoint already has a saved Entity match review")

        entity = entity_service.create_entity(
            db,
            organization_id=organization_id,
            knowledge_object_id=package.knowledge_object_id,
            entity_type=payload.entity_type,
            canonical_name=unknown_name,
            aliases=None,
            external_ids=None,
            language=knowledge_object.language or "und",
            actor_user_id=actor_user_id,
            commit=False,
        )
        decision = EntityResolutionDecision(
            organization_id=organization_id,
            package_id=package.id,
            knowledge_object_id=package.knowledge_object_id,
            local_id=payload.local_id,
            role=payload.role,
            unknown_name=unknown_name,
            candidate_entity_id=entity.id,
            suggestion_snapshot={
                "entity_id": str(entity.id),
                "canonical_name": entity.canonical_name,
                "entity_type": entity.entity_type,
                "matched_name": unknown_name,
                "similarity": 1.0,
                "match_reason": "human_created_new_entity",
            },
            decision="confirmed_match",
            notes=payload.notes,
            reviewer_user_id=actor_user_id,
        )
        db.add(decision)
        db.flush()
        event = EntityResolutionReviewEvent(
            organization_id=organization_id,
            decision_id=decision.id,
            from_decision=None,
            to_decision="confirmed_match",
            actor_user_id=actor_user_id,
            notes=payload.notes,
        )
        db.add(event)
        record_audit_log(
            db,
            organization_id=organization_id,
            user_id=actor_user_id,
            action="entity_resolution.new_entity_created",
            resource_type="entity_resolution_decision",
            resource_id=decision.id,
            new_value={
                "package_id": str(package.id),
                "knowledge_object_id": str(package.knowledge_object_id),
                "local_id": payload.local_id,
                "role": payload.role,
                "unknown_name": unknown_name,
                "entity_id": str(entity.id),
                "decision": decision.decision,
                "notes": payload.notes,
            },
        )

    record = knowledge_reconciliation_service.ingest(
        db,
        organization_id=organization_id,
        knowledge_object_id=package.knowledge_object_id,
        raw=package.raw,
        submitted_by=f"user:{actor_user_id}",
        actor_user_id=actor_user_id,
        reprocessed_from_id=package.id,
        entity_resolution_overrides={
            (payload.local_id, payload.role): EntityResolutionOverride(
                decision_id=decision.id,
                original_entity_id=entity.id,
                resolved_entity_id=entity.id,
                unknown_name=unknown_name,
            )
        },
    )
    return entity, decision, event, record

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
