"""Preview-first Entity merges that preserve source rows and graph provenance."""

import hashlib
import json
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.entity import Entity
from app.models.entity_merge_event import EntityMergeEvent
from app.models.entity_resolution_decision import EntityResolutionDecision
from app.models.enums import GraphNodeType, RelationshipStatus, RelationshipValidationStatus
from app.models.intent import Intent
from app.models.query_group import QueryGroup
from app.models.relationship import Relationship
from app.schemas.entity_merge import EntityMergeCreate
from app.services import entity_service, relationship_service
from app.services.audit import record_audit_log
from app.services import entity_alias_service, knowledge_graph_version_service


def _snapshot(entity: Entity) -> dict:
    return {
        "id": str(entity.id),
        "organization_id": str(entity.organization_id),
        "knowledge_object_id": str(entity.knowledge_object_id),
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "aliases": list(entity.aliases or []),
        "external_ids": dict(entity.external_ids or {}),
        "language": entity.language,
        "updated_at": entity.updated_at.isoformat() if entity.updated_at else None,
    }


def _load_pair(
    db: Session, *, source_entity_id: UUID, target_entity_id: UUID, organization_id: UUID, lock: bool,
) -> tuple[Entity, Entity]:
    if source_entity_id == target_entity_id:
        raise HTTPException(status_code=422, detail="Source and target Entities must differ")
    ids = sorted((source_entity_id, target_entity_id), key=str)
    query = select(Entity).where(Entity.organization_id == organization_id, Entity.id.in_(ids)).order_by(Entity.id)
    if lock:
        query = query.with_for_update()
    entities = db.execute(query).scalars().all()
    by_id = {entity.id: entity for entity in entities}
    source, target = by_id.get(source_entity_id), by_id.get(target_entity_id)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    if source.knowledge_object_id != target.knowledge_object_id:
        raise HTTPException(status_code=422, detail="Entities must belong to the same Knowledge Object")
    if source.merged_into_entity_id is not None or target.merged_into_entity_id is not None:
        raise HTTPException(status_code=409, detail="Merged Entities cannot be used as merge endpoints")
    return source, target


def _merge_conflicts(source: Entity, target: Entity) -> list[dict]:
    conflicts = []
    if source.entity_type != target.entity_type:
        conflicts.append({
            "kind": "entity_type_mismatch",
            "source_value": source.entity_type,
            "target_value": target.entity_type,
        })
    source_ids, target_ids = source.external_ids or {}, target.external_ids or {}
    for namespace in sorted(set(source_ids) & set(target_ids)):
        if source_ids[namespace] != target_ids[namespace]:
            conflicts.append({
                "kind": "external_id_conflict",
                "namespace": namespace,
                "source_value": source_ids[namespace],
                "target_value": target_ids[namespace],
            })
    return conflicts


def _impact(db: Session, *, source: Entity, target: Entity) -> dict:
    org_id, source_id, target_id = source.organization_id, source.id, target.id
    touched_claims = select(Claim.id).where(
        Claim.organization_id == org_id,
        Claim.knowledge_object_id == source.knowledge_object_id,
        or_(Claim.subject_entity_id == source_id, Claim.object_entity_id == source_id),
    ).subquery()
    claim_subjects = int(db.scalar(select(func.count(Claim.id)).where(
        Claim.organization_id == org_id, Claim.subject_entity_id == source_id,
    )) or 0)
    claim_objects = int(db.scalar(select(func.count(Claim.id)).where(
        Claim.organization_id == org_id, Claim.object_entity_id == source_id,
    )) or 0)
    claim_evidence_links = int(db.scalar(select(func.count(ClaimEvidence.id)).where(
        ClaimEvidence.organization_id == org_id, ClaimEvidence.claim_id.in_(select(touched_claims.c.id)),
    )) or 0)
    affected_claims = db.execute(select(Claim).where(
        Claim.organization_id == org_id,
        Claim.knowledge_object_id == source.knowledge_object_id,
        or_(
            Claim.subject_entity_id.in_((source_id, target_id)),
            Claim.object_entity_id.in_((source_id, target_id)),
        ),
    )).scalars().all()
    claim_groups: dict[tuple[str, str, str], list[Claim]] = {}
    for claim in affected_claims:
        subject_id = target_id if claim.subject_entity_id == source_id else claim.subject_entity_id
        object_id = target_id if claim.object_entity_id == source_id else claim.object_entity_id
        object_key = f"e:{object_id}" if object_id else f"v:{entity_service._name_key(claim.object_value or '')}"
        signature = (str(subject_id), entity_service._name_key(claim.predicate), object_key)
        claim_groups.setdefault(signature, []).append(claim)
    potential_duplicate_claims = sum(
        len(rows) - 1 for rows in claim_groups.values()
        if len(rows) > 1 and any(
            row.subject_entity_id == source_id or row.object_entity_id == source_id for row in rows
        )
    )
    projected_relationships = int(db.scalar(select(func.count(Relationship.id)).where(
        Relationship.organization_id == org_id,
        Relationship.source_claim_id.in_(select(touched_claims.c.id)),
    )) or 0)
    manual_edges = db.execute(select(Relationship).where(
        Relationship.organization_id == org_id,
        Relationship.source_claim_id.is_(None),
        or_(
            and_(Relationship.subject_type == GraphNodeType.ENTITY, Relationship.subject_id == source_id),
            and_(Relationship.object_type == GraphNodeType.ENTITY, Relationship.object_id == source_id),
        ),
    )).scalars().all()
    related_edges = db.execute(select(Relationship).where(
        Relationship.organization_id == org_id,
        or_(
            and_(Relationship.subject_type == GraphNodeType.ENTITY,
                 Relationship.subject_id.in_((source_id, target_id))),
            and_(Relationship.object_type == GraphNodeType.ENTITY,
                 Relationship.object_id.in_((source_id, target_id))),
        ),
    )).scalars().all()
    groups: dict[tuple, list[Relationship]] = {}
    for edge in related_edges:
        subject_id = target_id if edge.subject_type == GraphNodeType.ENTITY and edge.subject_id == source_id else edge.subject_id
        object_id = target_id if edge.object_type == GraphNodeType.ENTITY and edge.object_id == source_id else edge.object_id
        key = (edge.subject_type.value, str(subject_id), edge.predicate, edge.object_type.value, str(object_id))
        groups.setdefault(key, []).append(edge)
    potential_duplicate_edges = sum(len(rows) - 1 for rows in groups.values() if len(rows) > 1)

    return {
        "claims_subject": claim_subjects,
        "claims_object": claim_objects,
        "claims_total": int(db.scalar(select(func.count()).select_from(touched_claims)) or 0),
        "claim_evidence_links_preserved": claim_evidence_links,
        "potential_duplicate_claims_for_review": potential_duplicate_claims,
        "claim_projected_relationships_reconciled": projected_relationships,
        "manual_relationships_retargeted": len(manual_edges),
        "potential_duplicate_relationships_for_review": potential_duplicate_edges,
        "query_groups_retargeted": int(db.scalar(select(func.count(QueryGroup.id)).where(
            QueryGroup.organization_id == org_id, QueryGroup.target_entity_id == source_id,
        )) or 0),
        # Intents are immutable classification facts; their Entity pointer resolves through the retained redirect.
        "immutable_intents_redirected_at_read_time": int(db.scalar(select(func.count(Intent.id)).where(
            Intent.organization_id == org_id, Intent.entity_id == source_id,
        )) or 0),
        "entity_resolution_decisions_preserved": int(db.scalar(select(func.count(EntityResolutionDecision.id)).where(
            EntityResolutionDecision.organization_id == org_id,
            EntityResolutionDecision.candidate_entity_id == source_id,
        )) or 0),
    }


def _preview_payload(db: Session, *, source: Entity, target: Entity) -> dict:
    source_snapshot, target_snapshot = _snapshot(source), _snapshot(target)
    impact = _impact(db, source=source, target=target)
    conflicts = _merge_conflicts(source, target)
    token_payload = {
        "source": source_snapshot,
        "target": target_snapshot,
        "impact": impact,
        "blocking_conflicts": conflicts,
    }
    token = hashlib.sha256(json.dumps(token_payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {
        "source": source_snapshot,
        "target": target_snapshot,
        "impact": impact,
        "blocking_conflicts": conflicts,
        "mergeable": not conflicts,
        "preview_token": token,
    }


def preview_entity_merge(
    db: Session, *, source_entity_id: UUID, target_entity_id: UUID, organization_id: UUID,
) -> dict:
    source, target = _load_pair(
        db, source_entity_id=source_entity_id, target_entity_id=target_entity_id,
        organization_id=organization_id, lock=False,
    )
    return _preview_payload(db, source=source, target=target)


def merge_entities(
    db: Session,
    *,
    source_entity_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID,
    request: EntityMergeCreate,
) -> EntityMergeEvent:
    source, target = _load_pair(
        db, source_entity_id=source_entity_id, target_entity_id=request.target_entity_id,
        organization_id=organization_id, lock=True,
    )
    preview = _preview_payload(db, source=source, target=target)
    if preview["preview_token"] != request.preview_token:
        raise HTTPException(status_code=409, detail="Entity data changed after preview; request a new preview")
    if not preview["mergeable"]:
        raise HTTPException(status_code=409, detail={
            "message": "Merge has unresolved identity conflicts",
            "blocking_conflicts": preview["blocking_conflicts"],
        })

    source_before, target_before = _snapshot(source), _snapshot(target)
    graph_source_before = knowledge_graph_version_service.snapshot_entity(source)
    graph_target_before = knowledge_graph_version_service.snapshot_entity(target)
    claims = db.execute(select(Claim).where(
        Claim.organization_id == organization_id,
        Claim.knowledge_object_id == source.knowledge_object_id,
        or_(Claim.subject_entity_id == source.id, Claim.object_entity_id == source.id),
    ).order_by(Claim.id).with_for_update()).scalars().all()
    graph_claims_before = {str(claim.id): knowledge_graph_version_service.snapshot_claim(claim) for claim in claims}
    affected_claim_ids = [claim.id for claim in claims]
    edge_filters = [
        and_(Relationship.subject_type == GraphNodeType.ENTITY, Relationship.subject_id == source.id),
        and_(Relationship.object_type == GraphNodeType.ENTITY, Relationship.object_id == source.id),
    ]
    if affected_claim_ids:
        edge_filters.append(Relationship.source_claim_id.in_(affected_claim_ids))
    graph_edges_before_rows = db.scalars(select(Relationship).where(
        Relationship.organization_id == organization_id,
        or_(*edge_filters),
    ).order_by(Relationship.id).with_for_update()).all()
    graph_edges_before = {
        str(edge.id): knowledge_graph_version_service.snapshot_relationship(edge)
        for edge in graph_edges_before_rows
    }
    graph_edge_topics_before = {
        str(edge.id): knowledge_graph_version_service.relationship_topic_ids(db, edge)
        for edge in graph_edges_before_rows
    }
    for claim in claims:
        old_subject, old_object = claim.subject_entity_id, claim.object_entity_id
        if claim.subject_entity_id == source.id:
            claim.subject_entity_id = target.id
        if claim.object_entity_id == source.id:
            claim.object_entity_id = target.id
        db.flush()
        relationship_service.sync_relationship_from_claim(db, claim=claim, actor_user_id=actor_user_id)
        record_audit_log(
            db, organization_id=organization_id, user_id=actor_user_id,
            action="claim.entity_merge_retargeted", resource_type="claim", resource_id=claim.id,
            old_value={"subject_entity_id": str(old_subject),
                       "object_entity_id": str(old_object) if old_object else None},
            new_value={"subject_entity_id": str(claim.subject_entity_id),
                       "object_entity_id": str(claim.object_entity_id) if claim.object_entity_id else None,
                       "source_entity_id": str(source.id), "target_entity_id": str(target.id)},
        )

    direct_relationships = db.execute(select(Relationship).where(
        Relationship.organization_id == organization_id,
        or_(
            and_(Relationship.subject_type == GraphNodeType.ENTITY, Relationship.subject_id == source.id),
            and_(Relationship.object_type == GraphNodeType.ENTITY, Relationship.object_id == source.id),
        ),
    ).order_by(Relationship.id).with_for_update()).scalars().all()
    for edge in direct_relationships:
        old_subject, old_object = edge.subject_id, edge.object_id
        if edge.subject_type == GraphNodeType.ENTITY and edge.subject_id == source.id:
            edge.subject_id = target.id
        if edge.object_type == GraphNodeType.ENTITY and edge.object_id == source.id:
            edge.object_id = target.id
        if edge.validation_status not in (
            RelationshipValidationStatus.REJECTED,
            RelationshipValidationStatus.SUPERSEDED,
            RelationshipValidationStatus.RECONCILIATION_REQUIRED,
        ):
            relationship_service._record_relationship_review(
                db,
                relationship=edge,
                to_status=RelationshipValidationStatus.RECONCILIATION_REQUIRED,
                actor_user_id=actor_user_id,
                notes="An Entity merge changed a graph endpoint; relationship reconciliation is required.",
                action="relationship.entity_merge_retargeted",
            )
        record_audit_log(
            db, organization_id=organization_id, user_id=actor_user_id,
            action="relationship.entity_merge_retargeted", resource_type="relationship", resource_id=edge.id,
            old_value={"subject_id": str(old_subject), "object_id": str(old_object)},
            new_value={"subject_id": str(edge.subject_id), "object_id": str(edge.object_id),
                       "source_entity_id": str(source.id), "target_entity_id": str(target.id)},
        )

    groups = db.execute(select(QueryGroup).where(
        QueryGroup.organization_id == organization_id,
        QueryGroup.target_entity_id == source.id,
    ).order_by(QueryGroup.id).with_for_update()).scalars().all()
    for group in groups:
        group.target_entity_id = target.id
        record_audit_log(
            db, organization_id=organization_id, user_id=actor_user_id,
            action="query_group.entity_merge_retargeted", resource_type="query_group", resource_id=group.id,
            old_value={"target_entity_id": str(source.id)},
            new_value={"target_entity_id": str(target.id)},
        )

    merged_labels = [source.canonical_name, *(source.aliases or [])]
    target.aliases = entity_service._clean_aliases(target.canonical_name, [*(target.aliases or []), *merged_labels])
    target.external_ids = {**(target.external_ids or {}), **(source.external_ids or {})}
    source.merged_into_entity_id = target.id
    source.merged_at = datetime.now(timezone.utc)
    source.merged_by_user_id = actor_user_id
    db.flush()
    target_after = _snapshot(target)

    event = EntityMergeEvent(
        organization_id=organization_id,
        knowledge_object_id=source.knowledge_object_id,
        source_entity_id=source.id,
        target_entity_id=target.id,
        actor_user_id=actor_user_id,
        notes=request.notes,
        source_snapshot=source_before,
        target_before_snapshot=target_before,
        target_after_snapshot=target_after,
        impact_summary=preview["impact"],
    )
    db.add(event)
    db.flush()
    inherited_alias_events = entity_alias_service.record_merge_inheritance(
        db, organization_id=organization_id, knowledge_object_id=source.knowledge_object_id,
        target_entity_id=target.id, source_entity_id=source.id, labels=merged_labels,
        merge_event_id=event.id, actor_user_id=actor_user_id,
    )
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="entity.merged", resource_type="entity_merge_event", resource_id=event.id,
        old_value={"source_entity_id": str(source.id), "target_entity_id": str(target.id)},
        new_value={"merge_event_id": str(event.id), "target_entity_id": str(target.id),
                   "impact_summary": preview["impact"], "notes": request.notes},
    )
    graph_claims_after = {str(claim.id): knowledge_graph_version_service.snapshot_claim(claim) for claim in claims}
    edge_filters = []
    if graph_edges_before:
        edge_filters.append(Relationship.id.in_([UUID(key) for key in graph_edges_before]))
    if affected_claim_ids:
        # Claim projection sync may create a relationship that did not exist in
        # the pre-merge snapshot; include it in the same atomic graph revision.
        edge_filters.append(Relationship.source_claim_id.in_(affected_claim_ids))
    current_edges = db.scalars(select(Relationship).where(
        Relationship.organization_id == organization_id,
        or_(*edge_filters),
    ).order_by(Relationship.id)).all() if edge_filters else []
    graph_edges_after = {str(edge.id): knowledge_graph_version_service.snapshot_relationship(edge)
                         for edge in current_edges}
    current_edges_by_id = {str(edge.id): edge for edge in current_edges}

    graph_changes_by_topic: dict[UUID, list[dict]] = {
        source.knowledge_object_id: [
            knowledge_graph_version_service.change(
                "entity", source.id, graph_source_before, knowledge_graph_version_service.snapshot_entity(source),
            ),
            knowledge_graph_version_service.change(
                "entity", target.id, graph_target_before, knowledge_graph_version_service.snapshot_entity(target),
            ),
        ],
    }
    graph_changes_by_topic[source.knowledge_object_id].extend(
        knowledge_graph_version_service.changes_from_maps("claim", graph_claims_before, graph_claims_after)
    )
    graph_changes_by_topic[source.knowledge_object_id].extend(knowledge_graph_version_service.change(
        "entity_alias_event", alias_event.id, None,
        {"entity_id": str(alias_event.entity_id), "alias_label": alias_event.alias_label,
         "event_type": alias_event.event_type, "origin": alias_event.origin,
         "source_entity_id": str(alias_event.source_entity_id)},
    ) for alias_event in inherited_alias_events)
    for edge_change in knowledge_graph_version_service.changes_from_maps(
        "relationship", graph_edges_before, graph_edges_after,
    ):
        edge_id = edge_change["record_id"]
        topic_ids = graph_edge_topics_before.get(edge_id)
        if topic_ids is None:
            edge = current_edges_by_id.get(edge_id)
            topic_ids = (knowledge_graph_version_service.relationship_topic_ids(db, edge)
                         if edge is not None else set())
        for topic_id in topic_ids:
            graph_changes_by_topic.setdefault(topic_id, []).append(edge_change)
    for topic_id in sorted(graph_changes_by_topic, key=str):
        knowledge_graph_version_service.record_graph_revision(
            db, organization_id=organization_id, knowledge_object_ids={topic_id},
            actor_user_id=actor_user_id, change_summary="Entities merged",
            changes=graph_changes_by_topic[topic_id],
        )
    db.commit()
    db.refresh(event)
    return event


def list_entity_merge_events(
    db: Session, *, entity_id: UUID, organization_id: UUID, limit: int, offset: int,
) -> tuple[list[EntityMergeEvent], int]:
    entity = db.execute(select(Entity).where(
        Entity.id == entity_id, Entity.organization_id == organization_id,
    )).scalar_one_or_none()
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    query = select(EntityMergeEvent).where(
        EntityMergeEvent.organization_id == organization_id,
        or_(EntityMergeEvent.source_entity_id == entity_id, EntityMergeEvent.target_entity_id == entity_id),
    )
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = db.execute(
        query.order_by(EntityMergeEvent.created_at.desc(), EntityMergeEvent.id.desc()).limit(limit).offset(offset)
    ).scalars().all()
    return list(rows), total
