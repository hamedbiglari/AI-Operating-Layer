"""Point-in-time restore for an owned Knowledge Object and its recorded graph.

Restore appends a new snapshot/revision. Existing history is never rewritten.
Rows that may affect another topic, or legacy snapshots that are not complete
enough to recreate a record exactly, fail closed with HTTP 409.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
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
from app.models.knowledge_version import KnowledgeVersion
from app.models.relationship import Relationship
from app.models.relationship_evidence import RelationshipEvidence
from app.models.source import Source
from app.services import knowledge_graph_version_service as graph_history
from app.services import knowledge_service
from app.services.audit import record_audit_log


# Snapshot keys added after graph history was first deployed. A legacy event
# touching one of these rows cannot prove the omitted value at that point.
_LEGACY_REQUIRED = {
    "entity": {"merged_by_user_id"},
    "claim": {"confidence"},
    "relationship": {"owner_user_id"},
    "claim_evidence": {"notes"},
    "relationship_evidence": {"notes"},
    "evidence": {"subject_tested", "extraction_note", "source_generated"},
    "evidence_conflict": {"knowledge_object_id", "comparison", "reviewed_by_user_id", "reviewed_at"},
    "knowledge_gap": {"privacy_state", "owner_user_id"},
}

_CONFIG = {
    "entity": (Entity, graph_history.snapshot_entity, ("id", "organization_id", "knowledge_object_id")),
    "claim": (Claim, graph_history.snapshot_claim, ("id", "organization_id", "knowledge_object_id")),
    "relationship": (Relationship, graph_history.snapshot_relationship, ("id", "organization_id")),
    "claim_evidence": (ClaimEvidence, graph_history.snapshot_claim_evidence, ("id", "organization_id")),
    "relationship_evidence": (RelationshipEvidence, graph_history.snapshot_relationship_evidence,
                              ("id", "organization_id")),
    "evidence": (Evidence, graph_history.snapshot_evidence, ("id", "organization_id")),
    "evidence_conflict": (EvidenceConflict, graph_history.snapshot_conflict,
                          ("id", "organization_id", "knowledge_object_id")),
    "knowledge_gap": (KnowledgeGap, graph_history.snapshot_gap,
                      ("id", "organization_id", "knowledge_object_id")),
}
_DELETE_ORDER = (
    "knowledge_gap", "evidence_conflict", "relationship_evidence", "claim_evidence",
    "relationship", "claim", "entity", "evidence",
)
_UPSERT_ORDER = (
    "entity", "evidence", "claim", "relationship", "claim_evidence",
    "relationship_evidence", "evidence_conflict", "knowledge_gap",
)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def list_history_points(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID, limit: int, offset: int,
) -> dict[str, Any]:
    """Return unique saved timestamps with the metadata/graph version pair at each point."""
    metadata = db.scalars(select(KnowledgeVersion).where(
        KnowledgeVersion.organization_id == organization_id,
        KnowledgeVersion.knowledge_object_id == knowledge_object_id,
    ).order_by(KnowledgeVersion.created_at, KnowledgeVersion.version)).all()
    graph = db.scalars(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
    ).order_by(KnowledgeGraphVersion.created_at, KnowledgeGraphVersion.version)).all()

    excluded = graph_history.excluded_history_gap_ids(
        db, organization_id=organization_id, knowledge_object_id=knowledge_object_id, revisions=graph,
    )
    events: dict[datetime, list[tuple[str, Any]]] = defaultdict(list)
    for row in metadata:
        events[_utc(row.created_at)].append(("knowledge", row))
    for row in graph:
        events[_utc(row.created_at)].append(("graph", row))

    points = []
    knowledge_version = 0
    graph_version = 0
    for created_at in sorted(events):
        summaries = []
        # If both rows have the same timestamp, expose one coherent point after
        # both transaction events rather than an arbitrary half-state.
        for kind, row in sorted(events[created_at], key=lambda item: (item[0], item[1].version)):
            if kind == "knowledge":
                knowledge_version = row.version
            else:
                graph_version = row.version
            summary = (
                graph_history.graph_revision_read_view(row, excluded_gap_ids=excluded)["change_summary"]
                if kind == "graph" else row.change_summary
            )
            if summary:
                summaries.append(summary)
        points.append({
            "created_at": created_at,
            "knowledge_version": knowledge_version,
            "graph_version": graph_version,
            "change_summary": " · ".join(dict.fromkeys(summaries)) or "Saved knowledge state",
        })

    total = len(points)
    page = list(reversed(points))[offset:offset + limit]
    return {"items": page, "total": total, "limit": limit, "offset": offset}


def _target_graph_state(revisions: list[KnowledgeGraphVersion], target_version: int) -> dict[tuple[str, str], dict | None]:
    # Missing snapshots are not tombstones. Never turn incomplete history into deletes.
    for revision in revisions:
        for item in revision.changes or []:
            if not isinstance(item, dict):
                raise HTTPException(409, "Invalid graph history entry.")
            if item.get("kind") == "entity_alias_event":
                continue
            if not item.get("record_id") or any(
                field not in item or (item[field] is not None and not isinstance(item[field], dict))
                for field in ("before", "after")
            ):
                raise HTTPException(409, "Incomplete graph history snapshot.")
    state: dict[tuple[str, str], dict | None] = {}
    seen: set[tuple[str, str]] = set()
    for revision in revisions:
        if revision.version > target_version:
            break
        for item in revision.changes or []:
            kind = item.get("kind")
            if kind == "entity_alias_event":
                # Alias events are append-only provenance; they remain intact.
                continue
            if kind not in _CONFIG:
                raise HTTPException(status_code=409, detail=f"Restore is blocked by unsupported history kind: {kind}")
            key = (kind, str(item.get("record_id")))
            if key not in seen:
                state[key] = item.get("before")
                seen.add(key)
            state[key] = item.get("after")
    # Keys first observed after the selected point still existed in its
    # predecessor state according to the first recorded before value.
    for revision in revisions:
        if revision.version <= target_version:
            continue
        for item in revision.changes or []:
            kind = item.get("kind")
            if kind == "entity_alias_event":
                continue
            if kind not in _CONFIG:
                raise HTTPException(status_code=409, detail=f"Restore is blocked by unsupported history kind: {kind}")
            key = (kind, str(item.get("record_id")))
            if key not in seen:
                state[key] = item.get("before")
                seen.add(key)
    return state


def _evidence_topic_ids(db: Session, evidence_id: UUID) -> set[UUID]:
    topics = set(db.scalars(
        select(Claim.knowledge_object_id)
        .join(ClaimEvidence, ClaimEvidence.claim_id == Claim.id)
        .where(ClaimEvidence.evidence_id == evidence_id)
    ).all())
    relationship_ids = db.scalars(select(RelationshipEvidence.relationship_id).where(
        RelationshipEvidence.evidence_id == evidence_id
    )).all()
    for relationship_id in relationship_ids:
        relationship = db.get(Relationship, relationship_id)
        if relationship is not None:
            topics.update(graph_history.relationship_topic_ids(db, relationship))
    return topics


def _entity_topic_ids(db: Session, entity_id: UUID) -> set[UUID]:
    topics = set(db.scalars(select(Claim.knowledge_object_id).where(
        (Claim.subject_entity_id == entity_id) | (Claim.object_entity_id == entity_id)
    )).all())
    relations = db.scalars(select(Relationship).where(
        ((Relationship.subject_type == "entity") & (Relationship.subject_id == entity_id))
        | ((Relationship.object_type == "entity") & (Relationship.object_id == entity_id))
    )).all()
    for relation in relations:
        topics.update(graph_history.relationship_topic_ids(db, relation))
    entity = db.get(Entity, entity_id)
    if entity is not None:
        topics.add(entity.knowledge_object_id)
    return topics


def _assert_not_shared(db: Session, *, kind: str, row: Any, knowledge_object_id: UUID) -> None:
    topics: set[UUID] = set()
    if kind == "relationship":
        topics = graph_history.relationship_topic_ids(db, row)
    elif kind == "evidence":
        topics = _evidence_topic_ids(db, row.id)
    elif kind == "entity":
        topics = _entity_topic_ids(db, row.id)
    elif kind == "claim":
        relations = db.scalars(select(Relationship).where(Relationship.source_claim_id == row.id)).all()
        for relation in relations:
            topics.update(graph_history.relationship_topic_ids(db, relation))
    if topics - {knowledge_object_id}:
        raise HTTPException(status_code=409, detail="Restore would change a graph record shared with another knowledge object.")


def _get_scoped_row(
    db: Session, *, kind: str, record_id: UUID, organization_id: UUID, knowledge_object_id: UUID,
) -> Any | None:
    model = _CONFIG[kind][0]
    row = db.scalar(select(model).where(model.id == record_id, model.organization_id == organization_id).with_for_update())
    if row is None:
        other = db.get(model, record_id)
        if other is not None:
            raise HTTPException(status_code=409, detail="Recorded history points outside this organization's data.")
        return None

    if kind in {"entity", "claim", "knowledge_gap"} and row.knowledge_object_id != knowledge_object_id:
        raise HTTPException(status_code=409, detail="Restore would cross a knowledge-object boundary.")
    if kind == "evidence_conflict" and row.knowledge_object_id != knowledge_object_id:
        raise HTTPException(status_code=409, detail="Restore would cross a knowledge-object boundary.")
    if kind == "relationship" and knowledge_object_id not in graph_history.relationship_topic_ids(db, row):
        raise HTTPException(status_code=409, detail="Recorded relationship is no longer part of this knowledge graph.")
    if kind == "claim_evidence":
        topic_id = db.scalar(select(Claim.knowledge_object_id).where(Claim.id == row.claim_id))
        if topic_id != knowledge_object_id:
            raise HTTPException(status_code=409, detail="Recorded claim evidence is outside this knowledge graph.")
    if kind == "relationship_evidence":
        relation = db.get(Relationship, row.relationship_id)
        if relation is None or knowledge_object_id not in graph_history.relationship_topic_ids(db, relation):
            raise HTTPException(status_code=409, detail="Recorded relationship evidence is outside this knowledge graph.")
    return row


def _current_snapshot(db: Session, *, kind: str, row: Any) -> dict | None:
    return _CONFIG[kind][1](row)


def _ensure_complete_snapshot(kind: str, target: dict) -> None:
    missing = _LEGACY_REQUIRED.get(kind, set()) - set(target)
    if missing:
        fields = ", ".join(sorted(missing))
        raise HTTPException(
            status_code=409,
            detail=f"Exact restore is unavailable for this legacy {kind} snapshot; missing historical fields: {fields}.",
        )


def _column_value(model: type, key: str, value: Any) -> Any:
    column = model.__table__.columns.get(key)
    if column is None or value is None:
        return value
    enum_class = getattr(column.type, "enum_class", None)
    if enum_class is not None and not isinstance(value, enum_class):
        return enum_class(value)
    try:
        python_type = column.type.python_type
    except (AttributeError, NotImplementedError):
        python_type = None
    if python_type is UUID and not isinstance(value, UUID):
        return UUID(str(value))
    if python_type is datetime and isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


def _values_for_row(
    *, kind: str, target: dict, organization_id: UUID, knowledge_object_id: UUID,
) -> dict[str, Any]:
    model = _CONFIG[kind][0]
    fields = {column.name for column in model.__table__.columns}
    values = {key: _column_value(model, key, value) for key, value in target.items() if key in fields}
    values["organization_id"] = organization_id
    if "knowledge_object_id" in fields and kind in {"entity", "claim", "knowledge_gap"}:
        values["knowledge_object_id"] = knowledge_object_id
    return values


def _validate_references(db: Session, *, kind: str, values: dict[str, Any], organization_id: UUID,
                         user_id: UUID, knowledge_object_id: UUID) -> None:
    if kind == "evidence":
        source = db.scalar(select(Source).where(
            Source.id == values["source_id"], Source.organization_id == organization_id,
            Source.owner_user_id == user_id,
        ))
        if source is None:
            raise HTTPException(status_code=409, detail="A historical evidence source is no longer available to this user.")
    if kind == "relationship":
        for node_type, node_id in ((values["subject_type"], values["subject_id"]),
                                   (values["object_type"], values["object_id"])):
            node_type = str(getattr(node_type, "value", node_type))
            node_id = UUID(str(node_id))
            if node_type == "knowledge_object":
                node = db.scalar(select(KnowledgeObject).where(
                    KnowledgeObject.id == node_id, KnowledgeObject.organization_id == organization_id,
                    KnowledgeObject.owner_user_id == user_id,
                ))
                if node is None:
                    raise HTTPException(status_code=409, detail="A historical relationship endpoint is no longer available.")
            elif node_type == "entity":
                node = db.scalar(select(Entity).join(KnowledgeObject, KnowledgeObject.id == Entity.knowledge_object_id).where(
                    Entity.id == node_id, Entity.organization_id == organization_id,
                    KnowledgeObject.owner_user_id == user_id,
                ))
                if node is None:
                    raise HTTPException(status_code=409, detail="A historical relationship endpoint is no longer available.")
        source_id = values.get("source_id")
        if source_id is not None and db.scalar(select(Source.id).where(
            Source.id == source_id, Source.organization_id == organization_id, Source.owner_user_id == user_id,
        )) is None:
            raise HTTPException(status_code=409, detail="A historical relationship source is no longer available.")
        source_claim_id = values.get("source_claim_id")
        if source_claim_id is not None and db.scalar(select(Claim.id).where(
            Claim.id == source_claim_id, Claim.organization_id == organization_id,
            Claim.knowledge_object_id == knowledge_object_id,
        )) is None:
            raise HTTPException(status_code=409, detail="A historical source claim is no longer available.")
    if kind == "claim":
        for entity_id in (values["subject_entity_id"], values.get("object_entity_id")):
            if entity_id is None:
                continue
            entity = db.scalar(select(Entity).where(
                Entity.id == entity_id, Entity.organization_id == organization_id,
            ))
            if entity is None:
                raise HTTPException(status_code=409, detail="A historical claim endpoint is no longer available.")
    if kind == "claim_evidence":
        claim = db.scalar(select(Claim).where(
            Claim.id == values["claim_id"], Claim.organization_id == organization_id,
            Claim.knowledge_object_id == knowledge_object_id,
        ))
        evidence = db.scalar(select(Evidence).where(
            Evidence.id == values["evidence_id"], Evidence.organization_id == organization_id,
        ))
        if claim is None or evidence is None:
            raise HTTPException(status_code=409, detail="A historical claim-evidence link is no longer valid.")
    if kind == "relationship_evidence":
        relationship = db.scalar(select(Relationship).where(
            Relationship.id == values["relationship_id"], Relationship.organization_id == organization_id,
        ))
        evidence = db.scalar(select(Evidence).where(
            Evidence.id == values["evidence_id"], Evidence.organization_id == organization_id,
        ))
        if (relationship is None or evidence is None or
                knowledge_object_id not in graph_history.relationship_topic_ids(db, relationship)):
            raise HTTPException(status_code=409, detail="A historical relationship-evidence link is no longer valid.")
    if kind == "evidence_conflict":
        claim = db.scalar(select(Claim).where(
            Claim.id == values["claim_id"], Claim.organization_id == organization_id,
            Claim.knowledge_object_id == knowledge_object_id,
        ))
        evidence_ids = (values.get("supporting_evidence_id"), values.get("contradicting_evidence_id"))
        evidence_rows = [db.scalar(select(Evidence.id).where(
            Evidence.id == evidence_id, Evidence.organization_id == organization_id,
        )) for evidence_id in evidence_ids if evidence_id is not None]
        if claim is None or len(evidence_rows) != 2 or any(item is None for item in evidence_rows):
            raise HTTPException(status_code=409, detail="A historical conflict's claim or evidence is no longer available.")
    if kind == "knowledge_gap":
        conflict_id = values.get("source_evidence_conflict_id")
        if conflict_id is not None:
            conflict = db.scalar(select(EvidenceConflict).where(
                EvidenceConflict.id == conflict_id, EvidenceConflict.organization_id == organization_id,
                EvidenceConflict.knowledge_object_id == knowledge_object_id,
            ))
            if conflict is None:
                raise HTTPException(status_code=409, detail="A historical gap's conflict is no longer available.")


def _apply_row(
    db: Session, *, kind: str, target: dict, row: Any | None, organization_id: UUID,
    user_id: UUID, knowledge_object_id: UUID,
) -> Any:
    model = _CONFIG[kind][0]
    values = _values_for_row(kind=kind, target=target, organization_id=organization_id,
                             knowledge_object_id=knowledge_object_id)
    _validate_references(db, kind=kind, values=values, organization_id=organization_id,
                         user_id=user_id, knowledge_object_id=knowledge_object_id)
    if row is None:
        # A merge pointer is installed after all entities exist.
        if kind == "entity" and values.get("merged_into_entity_id") is not None:
            values["merged_into_entity_id"] = None
            values["merged_at"] = None
            values["merged_by_user_id"] = None
        row = model(**values)
        db.add(row)
        db.flush()
    else:
        for key, value in values.items():
            setattr(row, key, value)
        if kind == "entity" and row.merged_into_entity_id is not None:
            db.flush()
    return row


def _assert_canonical_gap_restore(
    db: Session, *, revisions: list[KnowledgeGraphVersion],
    organization_id: UUID, knowledge_object_id: UUID,
) -> None:
    """Reject ambiguous or private gap history before restoring any rows."""
    blocked = "Restore is unavailable for history containing non-canonical gaps."
    gap_ids: set[UUID] = set()
    for revision in revisions:
        for item in revision.changes or []:
            if not isinstance(item, dict):
                raise HTTPException(409, "Invalid graph history entry.")
            if item.get("kind") != "knowledge_gap":
                continue
            if not graph_history.visible_graph_changes([item]):
                raise HTTPException(409, blocked)
            try:
                gap_id = UUID(str(item["record_id"]))
                for side in ("before", "after"):
                    snapshot = item.get(side)
                    if snapshot is not None and UUID(str(snapshot["id"])) != gap_id:
                        raise ValueError("Snapshot identity mismatch")
            except (KeyError, TypeError, ValueError, AttributeError):
                raise HTTPException(409, "Invalid graph history entry.")
            gap_ids.add(gap_id)

    if not gap_ids:
        return

    # Current privacy and chat links can supersede an old shared snapshot.
    rows = db.scalars(select(KnowledgeGap).where(
        KnowledgeGap.organization_id == organization_id,
        KnowledgeGap.id.in_(gap_ids),
    ).with_for_update()).all()
    for row in rows:
        if (
            row.knowledge_object_id != knowledge_object_id
            or row.privacy_state != "shared"
            or row.owner_user_id is not None
        ):
            raise HTTPException(409, blocked)

    linked = db.scalar(select(ConversationResearchRequest.id).where(
        ConversationResearchRequest.organization_id == organization_id,
        ConversationResearchRequest.knowledge_gap_id.in_(gap_ids),
    ).limit(1))
    if linked is not None:
        raise HTTPException(409, blocked)


def _restore_graph(
    db: Session, *, revisions: list[KnowledgeGraphVersion], target_version: int,
    organization_id: UUID, knowledge_object_id: UUID, user_id: UUID, created_at: datetime,
) -> tuple[list[dict], int]:
    _assert_canonical_gap_restore(
        db, revisions=revisions, organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
    )
    targets = _target_graph_state(revisions, target_version)
    pending: dict[tuple[str, str], tuple[Any | None, dict | None, dict | None]] = {}
    for (kind, raw_id), target in targets.items():
        row = _get_scoped_row(db, kind=kind, record_id=UUID(raw_id), organization_id=organization_id,
                              knowledge_object_id=knowledge_object_id)
        current = _current_snapshot(db, kind=kind, row=row) if row is not None else None
        if current == target:
            continue
        if row is not None:
            _assert_not_shared(db, kind=kind, row=row, knowledge_object_id=knowledge_object_id)
        if target is not None:
            _ensure_complete_snapshot(kind, target)
        pending[(kind, raw_id)] = (row, current, target)

    if not pending:
        return [], target_version

    # Release merge references before removing old entities or applying a
    # historical merge graph. They are restored in the entity upsert pass.
    for (kind, _), (row, _, target) in pending.items():
        if kind == "entity" and row is not None and target is not None and row.merged_into_entity_id is not None:
            row.merged_into_entity_id = None
            row.merged_at = None
            row.merged_by_user_id = None
    db.flush()

    for kind in _DELETE_ORDER:
        for (row_kind, _), (row, _, target) in pending.items():
            if row_kind == kind and target is None and row is not None:
                _assert_not_shared(db, kind=kind, row=row, knowledge_object_id=knowledge_object_id)
                db.delete(row)
        db.flush()

    for kind in _UPSERT_ORDER:
        for (row_kind, raw_id), (row, _, target) in pending.items():
            if row_kind == kind and target is not None:
                _apply_row(db, kind=kind, target=target, row=row,
                           organization_id=organization_id, user_id=user_id,
                           knowledge_object_id=knowledge_object_id)
        db.flush()

    # Restore entity merge pointers only after all entity rows exist.
    for (kind, raw_id), (_, _, target) in pending.items():
        if kind != "entity" or target is None or target.get("merged_into_entity_id") is None:
            continue
        entity = db.scalar(select(Entity).where(
            Entity.id == UUID(raw_id), Entity.organization_id == organization_id,
            Entity.knowledge_object_id == knowledge_object_id,
        ).with_for_update())
        if entity is None:
            raise HTTPException(status_code=409, detail="A historical merged entity is no longer available.")
        entity.merged_into_entity_id = UUID(str(target["merged_into_entity_id"]))
        entity.merged_at = _column_value(Entity, "merged_at", target.get("merged_at"))
        entity.merged_by_user_id = _column_value(Entity, "merged_by_user_id", target.get("merged_by_user_id"))
    db.flush()

    changes = []
    for (kind, raw_id), (before_row, before_snapshot, target) in pending.items():
        if target is None:
            after_snapshot = None
        else:
            model = _CONFIG[kind][0]
            after_row = db.scalar(select(model).where(model.id == UUID(raw_id),
                                                      model.organization_id == organization_id))
            after_snapshot = _current_snapshot(db, kind=kind, row=after_row)
        item = graph_history.change(kind, raw_id, before_snapshot, after_snapshot)
        if item:
            changes.append(item)
    created = graph_history.record_graph_revision(
        db, organization_id=organization_id, knowledge_object_ids={knowledge_object_id},
        actor_user_id=user_id, change_summary=f"Restored graph to version {target_version}",
        changes=changes, created_at=created_at,
    )
    latest = created[0].version if created else target_version
    return changes, latest


def _restore_knowledge_point_impl(
    db: Session, *, knowledge_object_id: UUID, organization_id: UUID, user_id: UUID,
    target_knowledge_version: int, target_graph_version: int,
    expected_knowledge_version: int, expected_graph_version: int,
) -> dict[str, Any]:
    obj = db.scalar(select(KnowledgeObject).where(
        KnowledgeObject.id == knowledge_object_id,
        KnowledgeObject.organization_id == organization_id,
        KnowledgeObject.owner_user_id == user_id,
    ).with_for_update())
    if obj is None:
        raise HTTPException(status_code=404, detail="Knowledge object not found")

    latest_graph = db.scalar(select(func.max(KnowledgeGraphVersion.version)).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
    )) or 0
    if obj.version != expected_knowledge_version or latest_graph != expected_graph_version:
        raise HTTPException(status_code=409, detail="Knowledge changed while this restore was being prepared. Reload history and try again.")
    if target_knowledge_version < 1 or target_graph_version < 0:
        raise HTTPException(status_code=422, detail="Restore versions are outside the valid range.")
    if target_knowledge_version > obj.version or target_graph_version > latest_graph:
        raise HTTPException(status_code=404, detail="The selected history point does not exist.")

    metadata = db.scalar(select(KnowledgeVersion).where(
        KnowledgeVersion.organization_id == organization_id,
        KnowledgeVersion.knowledge_object_id == knowledge_object_id,
        KnowledgeVersion.version == target_knowledge_version,
    ))
    if metadata is None:
        raise HTTPException(status_code=404, detail="Knowledge version not found")
    if "category_id" not in metadata.snapshot or metadata.snapshot.get("snapshot_schema") != 2:
        raise HTTPException(status_code=409, detail="Exact metadata restore is unavailable for this legacy snapshot; its category and schema version were not recorded.")

    revisions = db.scalars(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
    ).order_by(KnowledgeGraphVersion.version)).all()
    if target_graph_version and not any(item.version == target_graph_version for item in revisions):
        raise HTTPException(status_code=404, detail="Graph version not found")
    # A history point is the state after all events sharing a saved timestamp.
    graph_at = next((r.created_at for r in revisions if r.version == target_graph_version), None)
    point_at = max(_utc(metadata.created_at), _utc(graph_at)) if graph_at else _utc(metadata.created_at)
    visible_metadata = db.scalar(select(func.max(KnowledgeVersion.version)).where(
        KnowledgeVersion.organization_id == organization_id,
        KnowledgeVersion.knowledge_object_id == knowledge_object_id,
        KnowledgeVersion.created_at <= point_at,
    ))
    visible_graph = max((r.version for r in revisions if _utc(r.created_at) <= point_at), default=0)
    if (visible_metadata, visible_graph) != (target_knowledge_version, target_graph_version):
        raise HTTPException(status_code=409, detail="These versions never formed one saved history point.")
    target_snapshot = metadata.snapshot
    if target_snapshot.get("category_id") is not None:
        from app.models.knowledge_schema import Category
        category = db.scalar(select(Category).where(
            Category.id == UUID(str(target_snapshot["category_id"])),
            Category.organization_id == organization_id,
        ))
        if category is None:
            raise HTTPException(status_code=409, detail="The selected version's category is no longer available.")

    old_snapshot = knowledge_service._serialize_snapshot(obj)
    restore_timestamp = datetime.now(timezone.utc)
    graph_changes, _ = _restore_graph(
        db, revisions=revisions, target_version=target_graph_version,
        organization_id=organization_id, knowledge_object_id=knowledge_object_id, user_id=user_id,
        created_at=restore_timestamp,
    )
    target_values = {key: target_snapshot.get(key) for key in (
        "canonical_name", "slug", "object_type", "category_id", "description", "status",
        "language", "confidence", "public_visibility", "ai_visibility",
    )}
    target_values["category_id"] = UUID(str(target_values["category_id"])) if target_values["category_id"] else None
    target_values["status"] = _column_value(KnowledgeObject, "status", target_values["status"])
    for key, value in target_values.items():
        setattr(obj, key, value)

    metadata_changed = old_snapshot != knowledge_service._serialize_snapshot(obj)
    if metadata_changed:
        knowledge_service._snapshot_and_bump_version(
            db, obj=obj,
            change_summary=f"Restored to knowledge version {target_knowledge_version} / graph version {target_graph_version}",
            actor_user_id=user_id, created_at=restore_timestamp,
        )

    record_audit_log(
        db, organization_id=organization_id, user_id=user_id, action="knowledge_object.restored",
        resource_type="knowledge_object", resource_id=knowledge_object_id,
        old_value={"knowledge_version": expected_knowledge_version, "graph_version": expected_graph_version},
        new_value={
            "target_knowledge_version": target_knowledge_version, "target_graph_version": target_graph_version,
            "knowledge_metadata_changed": metadata_changed, "graph_records_changed": len(graph_changes),
            "restored_at": restore_timestamp.isoformat(),
        },
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="The selected point conflicts with current graph references; no changes were saved.") from exc
    db.refresh(obj)
    new_graph_version = db.scalar(select(func.max(KnowledgeGraphVersion.version)).where(
        KnowledgeGraphVersion.organization_id == organization_id,
        KnowledgeGraphVersion.knowledge_object_id == knowledge_object_id,
    )) or 0
    return {
        "knowledge_object_id": str(knowledge_object_id),
        "restored_to": {"knowledge_version": target_knowledge_version, "graph_version": target_graph_version},
        "head": {"knowledge_version": obj.version, "graph_version": new_graph_version},
        "changes": {"knowledge_metadata": metadata_changed, "graph_records": len(graph_changes)},
        "history_preserved": True,
    }


def restore_knowledge_point(
    db: Session, *, knowledge_object_id: UUID, organization_id: UUID, user_id: UUID,
    target_knowledge_version: int, target_graph_version: int,
    expected_knowledge_version: int, expected_graph_version: int,
) -> dict[str, Any]:
    """Guarantee any failed preflight or write leaves the session unchanged."""
    try:
        return _restore_knowledge_point_impl(
            db, knowledge_object_id=knowledge_object_id, organization_id=organization_id, user_id=user_id,
            target_knowledge_version=target_knowledge_version, target_graph_version=target_graph_version,
            expected_knowledge_version=expected_knowledge_version, expected_graph_version=expected_graph_version,
        )
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The selected point conflicts with current graph references; no changes were saved.",
        ) from exc
    except Exception:
        db.rollback()
        raise
