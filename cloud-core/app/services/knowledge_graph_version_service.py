"""Tenant-scoped, append-only change history for Knowledge Object graphs."""

from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.conversation import ConversationResearchRequest
from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.entity import Entity
from app.models.evidence import Evidence
from app.models.evidence_conflict import EvidenceConflict
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.knowledge_object import KnowledgeObject
from app.models.relationship import Relationship
from app.models.relationship_evidence import RelationshipEvidence


def _value(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {str(key): _value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_value(item) for item in value]
    return value


def snapshot_entity(row: Entity | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "entity_type": row.entity_type, "canonical_name": row.canonical_name,
        "aliases": row.aliases or [], "external_ids": row.external_ids or {}, "language": row.language,
        "merged_into_entity_id": row.merged_into_entity_id, "merged_at": row.merged_at,
        "merged_by_user_id": row.merged_by_user_id,
    })


def snapshot_claim(row: Claim | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "subject_entity_id": row.subject_entity_id, "predicate": row.predicate,
        "object_entity_id": row.object_entity_id, "object_value": row.object_value,
        "claim_type": row.claim_type, "section_key": row.section_key, "status": row.status,
        "evidence_strength": row.evidence_strength, "confidence": row.confidence, "human_reviewed": row.human_reviewed,
        "source_generated": row.source_generated, "relationship_origin": row.relationship_origin,
    })


def snapshot_relationship(row: Relationship | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "owner_user_id": row.owner_user_id,
        "subject_type": row.subject_type, "subject_id": row.subject_id,
        "predicate": row.predicate, "object_type": row.object_type, "object_id": row.object_id,
        "status": row.status, "validation_status": row.validation_status, "origin": row.origin,
        "confidence": row.confidence, "source_id": row.source_id, "source_claim_id": row.source_claim_id,
    })


def snapshot_claim_evidence(row: ClaimEvidence | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "claim_id": row.claim_id, "evidence_id": row.evidence_id,
        "relation": row.relation, "weight": row.weight, "notes": row.notes,
    })


def snapshot_relationship_evidence(row: RelationshipEvidence | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "relationship_id": row.relationship_id, "evidence_id": row.evidence_id,
        "relation": row.relation, "notes": row.notes,
    })


def snapshot_evidence(row: Evidence | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "source_id": row.source_id, "document_id": row.document_id,
        "document_element_id": row.document_element_id, "document_chunk_id": row.document_chunk_id,
        "page_number": row.page_number, "location": row.location, "kind": row.kind,
        "study_type": row.study_type, "summary": row.summary, "sample_size": row.sample_size,
        "population": row.population, "directness": row.directness,
        "evidence_route": row.evidence_route, "evidence_about": row.evidence_about,
        "subject_tested": row.subject_tested, "extraction_note": row.extraction_note,
        "basis": row.basis, "extraction_confidence": row.extraction_confidence,
        "status": row.status, "human_reviewed": row.human_reviewed,
        "evidence_strength": row.evidence_strength, "source_generated": row.source_generated,
    })


def snapshot_conflict(row: EvidenceConflict | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "claim_id": row.claim_id,
        "knowledge_object_id": row.knowledge_object_id, "status": row.status,
        "comparison": row.comparison, "reviewed_by_user_id": row.reviewed_by_user_id,
        "reviewed_at": row.reviewed_at, "supporting_evidence_id": row.supporting_evidence_id,
        "contradicting_evidence_id": row.contradicting_evidence_id,
        "resolution_note": row.resolution_note,
    })


def snapshot_gap(row: KnowledgeGap | None) -> dict | None:
    if row is None:
        return None
    return _value({
        "snapshot_schema": 2, "id": row.id, "privacy_state": row.privacy_state,
        "owner_user_id": row.owner_user_id, "gap_type": row.gap_type, "description": row.description,
        "priority": row.priority, "status": row.status,
        "recommended_action": row.recommended_action,
        "source_evidence_conflict_id": row.source_evidence_conflict_id,
        "reason": row.reason, "existing_evidence": row.existing_evidence,
        "missing_evidence": row.missing_evidence, "suggested_resolution": row.suggested_resolution,
    })


def change(kind: str, record_id: UUID | str, before: dict | None, after: dict | None) -> dict:
    if before == after:
        return {}
    operation = "created" if before is None else "deleted" if after is None else "updated"
    return {"kind": kind, "record_id": str(record_id), "operation": operation, "before": before, "after": after}


def changes_from_maps(kind: str, before: dict[str, dict], after: dict[str, dict]) -> list[dict]:
    changes = []
    for record_id in sorted(set(before) | set(after)):
        item = change(kind, record_id, before.get(record_id), after.get(record_id))
        if item:
            changes.append(item)
    return changes


def claim_relationship_snapshots(db: Session, *, claim_id: UUID) -> dict[str, dict]:
    rows = db.scalars(select(Relationship).where(Relationship.source_claim_id == claim_id)).all()
    return {str(row.id): snapshot_relationship(row) for row in rows}


def claim_graph_topic_ids(db: Session, *, claim_id: UUID) -> set[UUID]:
    claim = db.scalar(select(Claim).where(Claim.id == claim_id))
    if claim is None:
        return set()
    topics = {claim.knowledge_object_id}
    for relationship in db.scalars(select(Relationship).where(Relationship.source_claim_id == claim_id)).all():
        topics.update(relationship_topic_ids(db, relationship))
    return topics


def relationship_topic_ids(db: Session, row: Relationship) -> set[UUID]:
    topics: set[UUID] = set()
    if row.source_claim_id is not None:
        claim_topic = db.scalar(select(Claim.knowledge_object_id).where(Claim.id == row.source_claim_id))
        if claim_topic is not None:
            topics.add(claim_topic)
    for node_type, node_id in ((row.subject_type, row.subject_id), (row.object_type, row.object_id)):
        kind = str(getattr(node_type, "value", node_type))
        if kind == "knowledge_object":
            topics.add(node_id)
        elif kind == "entity":
            entity_topic = db.scalar(select(Entity.knowledge_object_id).where(Entity.id == node_id))
            if entity_topic is not None:
                topics.add(entity_topic)
    return topics


def evidence_is_in_topic(db: Session, *, evidence_id: UUID, knowledge_object_id: UUID) -> bool:
    """Whether an Evidence node is already represented in this graph through any link."""
    claim_link = db.scalar(
        select(ClaimEvidence.id)
        .join(Claim, Claim.id == ClaimEvidence.claim_id)
        .where(ClaimEvidence.evidence_id == evidence_id, Claim.knowledge_object_id == knowledge_object_id)
        .limit(1)
    )
    if claim_link is not None:
        return True
    relationship_ids = db.scalars(
        select(RelationshipEvidence.relationship_id)
        .where(RelationshipEvidence.evidence_id == evidence_id)
    ).all()
    for relationship_id in relationship_ids:
        relationship = db.get(Relationship, relationship_id)
        if relationship is not None and knowledge_object_id in relationship_topic_ids(db, relationship):
            return True
    return False



def _canonical_graph_change_allowed(item: dict) -> bool:
    """Require complete, identity-consistent public gap snapshots."""
    if item.get("kind") != "knowledge_gap":
        return True
    if "before" not in item or "after" not in item:
        return False
    try:
        record_id = UUID(str(item["record_id"]))
        present = [item[key] for key in ("before", "after") if item[key] is not None]
        return bool(present) and all(
            isinstance(snapshot, dict)
            and snapshot.get("snapshot_schema") == 2
            and snapshot.get("privacy_state") == "shared"
            and "owner_user_id" in snapshot
            and snapshot["owner_user_id"] is None
            and UUID(str(snapshot.get("id"))) == record_id
            for snapshot in present
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def excluded_history_gap_ids(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID,
    revisions: list[KnowledgeGraphVersion] | None = None,
) -> set[UUID]:
    """Check the whole timeline and current privacy, independent of pagination."""
    if revisions is None:
        revisions = db.scalars(select(KnowledgeGraphVersion).where(
            KnowledgeGraphVersion.organization_id == organization_id,
            KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
        )).all()
    ids: set[UUID] = set()
    excluded: set[UUID] = set()
    for revision in revisions:
        for item in revision.changes or []:
            if not isinstance(item, dict) or item.get("kind") != "knowledge_gap":
                continue
            try:
                gap_id = UUID(str(item.get("record_id")))
            except (TypeError, ValueError, AttributeError):
                continue
            ids.add(gap_id)
            if not _canonical_graph_change_allowed(item):
                excluded.add(gap_id)
    if not ids:
        return excluded
    rows = db.scalars(select(KnowledgeGap).where(
        KnowledgeGap.organization_id == organization_id,
        KnowledgeGap.id.in_(ids),
    )).all()
    excluded.update(row.id for row in rows if (
        row.privacy_state != "shared" or row.owner_user_id is not None
        or row.knowledge_object_id != knowledge_object_id
    ))
    excluded.update(db.scalars(select(ConversationResearchRequest.knowledge_gap_id).where(
        ConversationResearchRequest.organization_id == organization_id,
        ConversationResearchRequest.knowledge_gap_id.in_(ids),
    )).all())
    return excluded


def record_graph_revision(
    db: Session,
    *,
    organization_id: UUID,
    knowledge_object_ids: set[UUID] | list[UUID] | tuple[UUID, ...],
    actor_user_id: UUID | None,
    change_summary: str,
    changes: list[dict],
    created_at: datetime | None = None,
) -> list[KnowledgeGraphVersion]:
    clean_changes = [
        _value(item)
        for item in changes
        if item and _canonical_graph_change_allowed(item)
    ]
    filtered = len(clean_changes) != len([item for item in changes if item])
    if not clean_changes:
        return []
    revisions = []
    for object_id in sorted(set(knowledge_object_ids), key=str):
        object_exists = db.scalar(select(KnowledgeObject.id).where(
            KnowledgeObject.id == object_id, KnowledgeObject.organization_id == organization_id,
        ).with_for_update())
        if object_exists is None:
            raise HTTPException(status_code=404, detail="Knowledge object not found")
        latest = db.scalar(select(func.max(KnowledgeGraphVersion.version)).where(
            KnowledgeGraphVersion.organization_id == organization_id,
            KnowledgeGraphVersion.knowledge_object_id == object_id,
        )) or 0
        pending = [row.version for row in db.new if isinstance(row, KnowledgeGraphVersion)
                   and row.organization_id == organization_id and row.knowledge_object_id == object_id]
        revision_values = {
            "organization_id": organization_id,
            "knowledge_object_id": object_id,
            "version": max([latest, *pending]) + 1,
            "change_summary": "Graph history updated" if filtered else (change_summary.strip()[:500] or "Graph changed"),
            "changes": clean_changes,
            "created_by": None if filtered else actor_user_id,
        }
        if created_at is not None:
            revision_values["created_at"] = created_at
        revision = KnowledgeGraphVersion(**revision_values)
        db.add(revision)
        db.flush()
        revisions.append(revision)
    return revisions


def visible_graph_changes(changes: list[dict], *, excluded_gap_ids: set[UUID] | frozenset[UUID] = frozenset()) -> list[dict]:
    """Return detached canonical history without private gap snapshots."""
    return [
        deepcopy(item)
        for item in (changes or [])
        if isinstance(item, dict)
        and _canonical_graph_change_allowed(item)
        and (item.get("kind") != "knowledge_gap"
             or UUID(str(item["record_id"])) not in excluded_gap_ids)
    ]


def graph_revision_read_view(revision: KnowledgeGraphVersion, *, excluded_gap_ids: set[UUID] | frozenset[UUID] = frozenset()) -> dict:
    """Build a safe response without mutating persisted history."""
    changes = visible_graph_changes(revision.changes, excluded_gap_ids=excluded_gap_ids)
    filtered = len(changes) != len(revision.changes or [])

    return {
        "id": revision.id,
        "organization_id": revision.organization_id,
        "knowledge_object_id": revision.knowledge_object_id,
        "version": revision.version,
        "change_summary": (
            "Graph history updated"
            if filtered else revision.change_summary
        ),
        "changes": changes,
        "created_by": None if filtered else revision.created_by,
        "created_at": revision.created_at,
    }


def list_versions(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID, limit: int, offset: int,
) -> tuple[int, list[dict]]:
    base = select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(base.order_by(KnowledgeGraphVersion.version.desc())
                      .limit(limit).offset(offset)).all()
    excluded = excluded_history_gap_ids(
        db, organization_id=organization_id, knowledge_object_id=knowledge_object_id,
    )
    return total, [graph_revision_read_view(row, excluded_gap_ids=excluded) for row in rows]


def compare_versions(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID, from_version: int, to_version: int,
) -> dict:
    if from_version < 0 or to_version < 0 or from_version > to_version:
        raise HTTPException(status_code=422, detail="Graph versions must be non-negative and from_version <= to_version")
    latest = db.scalar(select(func.max(KnowledgeGraphVersion.version)).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
    )) or 0
    if to_version > latest:
        raise HTTPException(status_code=404, detail="Graph version not found")
    rows = db.scalars(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
        KnowledgeGraphVersion.version > from_version,
        KnowledgeGraphVersion.version <= to_version,
    ).order_by(KnowledgeGraphVersion.version)).all()
    excluded = excluded_history_gap_ids(
        db, organization_id=organization_id, knowledge_object_id=knowledge_object_id,
    )
    reduced: dict[tuple[str, str], dict] = {}
    for revision in rows:
        for item in visible_graph_changes(revision.changes, excluded_gap_ids=excluded):
            key = (item["kind"], item["record_id"])
            if key not in reduced:
                reduced[key] = {"kind": key[0], "record_id": key[1], "before": item.get("before"),
                                "after": item.get("after")}
            else:
                reduced[key]["after"] = item.get("after")
    changes = []
    transitions = []
    for item in reduced.values():
        if item["before"] == item["after"]:
            continue
        before, after = item["before"] or {}, item["after"] or {}
        item["operation"] = "created" if item["before"] is None else "deleted" if item["after"] is None else "updated"
        changes.append(item)
        if item["kind"] == "relationship":
            for field in ("status", "validation_status"):
                if before.get(field) != after.get(field):
                    transitions.append({"relationship_id": item["record_id"], "field": field,
                                        "from": before.get(field), "to": after.get(field)})
    changes.sort(key=lambda item: (item["kind"], item["record_id"]))
    transitions.sort(key=lambda item: (item["relationship_id"], item["field"]))
    return {"knowledge_object_id": str(knowledge_object_id), "from_version": from_version,
            "to_version": to_version, "changes": changes, "relationship_status_transitions": transitions}
