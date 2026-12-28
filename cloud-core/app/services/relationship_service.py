"""
Relationship (graph edge) service.

`_NODE_TYPE_TO_MODEL` is the resolver for the polymorphic subject/object
references described in app/models/relationship.py: given a
GraphNodeType tag and a UUID, look the row up in the RIGHT table AND
verify it belongs to the caller's organization, using the same
`get_tenant_scoped_or_404` every other tenant-owned lookup uses. This is
what stops a relationship from being created pointing at another
organization's Entity or Knowledge Object.
"""

from collections import deque
from uuid import UUID

from sqlalchemy import String, and_, case, func, literal, or_, select, union_all
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.schemas.common import SortDirection, SortParams, apply_sort
from app.schemas.relationship import (
    KnowledgeGraphAuditSummaryRead, KnowledgeNeighborhoodRead, KnowledgeNodeSearchRead, KnowledgePathNode,
    KnowledgePathRead, KnowledgePathStep, RelationshipRead,
)

from app.models.entity import Entity
from app.models.enums import (
    ClaimStatus,
    EvidenceRelation,
    EvidenceStatus,
    GraphNodeType,
    RelationshipOrigin,
    RelationshipStatus,
    RelationshipValidationStatus,
)
from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.evidence import Evidence
from app.models.graph_saved_view import GraphSavedView
from app.models.knowledge_object import KnowledgeObject
from app.models.publication_integrity import RETRACTED_STATUS_VALUES
from app.models.relationship import Relationship
from app.models.relationship_review_event import RelationshipReviewEvent
from app.graph.relationship_predicates import validate_relationship_endpoints
from app.models.relationship_evidence import RelationshipEvidence
from app.models.source import Source
from app.services.audit import record_audit_log
from app.services.evidence_service import get_evidence_or_404

_NODE_TYPE_TO_MODEL = {
    GraphNodeType.ENTITY: Entity,
    GraphNodeType.KNOWLEDGE_OBJECT: KnowledgeObject,
}

_REVIEW_TRANSITIONS = {
    RelationshipValidationStatus.CANDIDATE: {
        RelationshipValidationStatus.EXTRACTED,
        RelationshipValidationStatus.RECONCILIATION_REQUIRED,
        RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
        RelationshipValidationStatus.REJECTED,
        RelationshipValidationStatus.SUPERSEDED,
    },
    RelationshipValidationStatus.EXTRACTED: {
        RelationshipValidationStatus.RECONCILIATION_REQUIRED,
        RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
        RelationshipValidationStatus.REJECTED,
        RelationshipValidationStatus.SUPERSEDED,
    },
    RelationshipValidationStatus.RECONCILIATION_REQUIRED: {
        RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
        RelationshipValidationStatus.REJECTED,
        RelationshipValidationStatus.SUPERSEDED,
    },
    RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED: {
        RelationshipValidationStatus.RECONCILIATION_REQUIRED,
        RelationshipValidationStatus.VALIDATED,
        RelationshipValidationStatus.REJECTED,
        RelationshipValidationStatus.SUPERSEDED,
    },
    RelationshipValidationStatus.VALIDATED: {
        RelationshipValidationStatus.RECONCILIATION_REQUIRED,
        RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
        RelationshipValidationStatus.REJECTED,
        RelationshipValidationStatus.SUPERSEDED,
    },
    RelationshipValidationStatus.REJECTED: {
        RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
        RelationshipValidationStatus.SUPERSEDED,
    },
    RelationshipValidationStatus.SUPERSEDED: set(),
}


def _record_graph_change(
    db: Session, *, relationship: Relationship, before: dict | None, actor_user_id: UUID | None,
    summary: str, extra_changes: list[dict] | None = None,
    extra_changes_by_topic: dict[UUID, list[dict]] | None = None,
) -> None:
    from app.services import knowledge_graph_version_service as graph_versions

    for topic_id in graph_versions.relationship_topic_ids(db, relationship):
        graph_versions.record_graph_revision(
            db, organization_id=relationship.organization_id, knowledge_object_ids={topic_id},
            actor_user_id=actor_user_id, change_summary=summary,
            changes=[graph_versions.change("relationship", relationship.id, before,
                                           graph_versions.snapshot_relationship(relationship)),
                     *(extra_changes or []), *((extra_changes_by_topic or {}).get(topic_id, []))],
        )


def _relationship_evidence_rollup_query(
    *, organization_id: UUID, user_id: UUID, relationship_ids: set[UUID] | None = None,
):
    """Expose direct and Claim-linked evidence as one edge-level view.

    If the same evidence item is explicitly linked through both paths, count
    the direct RelationshipEvidence link once and do not double-count the
    ClaimEvidence projection.
    """
    direct = select(
        RelationshipEvidence.relationship_id.label("relationship_id"),
        RelationshipEvidence.evidence_id.label("evidence_id"),
        RelationshipEvidence.relation.label("relation"),
    ).join(Relationship, Relationship.id == RelationshipEvidence.relationship_id).join(
        Evidence, Evidence.id == RelationshipEvidence.evidence_id
    ).join(Source, Source.id == Evidence.source_id).where(
        RelationshipEvidence.organization_id == organization_id,
        Relationship.organization_id == organization_id,
        _relationship_visible_to_user(organization_id=organization_id, user_id=user_id),
        Evidence.organization_id == organization_id,
        Source.organization_id == organization_id,
        Source.owner_user_id == user_id,
        Source.publication_integrity_status.notin_(RETRACTED_STATUS_VALUES),
    )
    projected = (
        select(
            Relationship.id.label("relationship_id"),
            ClaimEvidence.evidence_id.label("evidence_id"),
            ClaimEvidence.relation.label("relation"),
        )
        .join(Claim, Claim.id == Relationship.source_claim_id)
        .join(ClaimEvidence, ClaimEvidence.claim_id == Claim.id)
        .join(Evidence, Evidence.id == ClaimEvidence.evidence_id)
        .join(Source, Source.id == Evidence.source_id)
        .join(KnowledgeObject, KnowledgeObject.id == Claim.knowledge_object_id)
        .where(
            Relationship.organization_id == organization_id,
            Relationship.owner_user_id == user_id,
            Claim.organization_id == organization_id,
            KnowledgeObject.organization_id == organization_id,
            KnowledgeObject.owner_user_id == user_id,
            ClaimEvidence.organization_id == organization_id,
            Evidence.organization_id == organization_id,
            Source.organization_id == organization_id,
            Source.owner_user_id == user_id,
            Source.publication_integrity_status.notin_(RETRACTED_STATUS_VALUES),
            ~select(RelationshipEvidence.id).where(
                RelationshipEvidence.organization_id == organization_id,
                RelationshipEvidence.relationship_id == Relationship.id,
                RelationshipEvidence.evidence_id == ClaimEvidence.evidence_id,
            ).correlate(Relationship).exists(),
        )
    )
    if relationship_ids is not None:
        direct = direct.where(RelationshipEvidence.relationship_id.in_(relationship_ids))
        projected = projected.where(Relationship.id.in_(relationship_ids))
    return union_all(direct, projected).subquery("relationship_evidence_rollup")


def _node_owned_clause(node_type_col, node_id_col, *, organization_id: UUID, user_id: UUID):
    """SQL predicate for a polymorphic node that belongs to this user.

    Old edges may have pointed at another member's node before per-user
    isolation existed. Check both endpoints on every read so those rows fail closed.
    """
    entity_owned = select(Entity.id).join(
        KnowledgeObject, KnowledgeObject.id == Entity.knowledge_object_id,
    ).where(
        Entity.id == node_id_col,
        Entity.organization_id == organization_id,
        KnowledgeObject.organization_id == organization_id,
        KnowledgeObject.owner_user_id == user_id,
    ).correlate(Relationship).exists()
    knowledge_owned = select(KnowledgeObject.id).where(
        KnowledgeObject.id == node_id_col,
        KnowledgeObject.organization_id == organization_id,
        KnowledgeObject.owner_user_id == user_id,
    ).correlate(Relationship).exists()
    return or_(
        and_(node_type_col == GraphNodeType.ENTITY, entity_owned),
        and_(node_type_col == GraphNodeType.KNOWLEDGE_OBJECT, knowledge_owned),
    )


def _relationship_visible_to_user(*, organization_id: UUID, user_id: UUID):
    """Fail-closed ownership predicate for a relationship and both endpoints."""
    source_owned = or_(
        Relationship.source_id.is_(None),
        select(Source.id).where(
            Source.id == Relationship.source_id,
            Source.organization_id == organization_id,
            Source.owner_user_id == user_id,
        ).correlate(Relationship).exists(),
    )
    return and_(
        Relationship.organization_id == organization_id,
        Relationship.owner_user_id == user_id,
        source_owned,
        _node_owned_clause(Relationship.subject_type, Relationship.subject_id,
                           organization_id=organization_id, user_id=user_id),
        _node_owned_clause(Relationship.object_type, Relationship.object_id,
                           organization_id=organization_id, user_id=user_id),
    )


def search_knowledge_nodes(
    db: Session, *, organization_id: UUID, user_id: UUID, query: str, node_type: GraphNodeType | None,
    limit: int, offset: int, topic_ids: list[UUID] | None = None,
) -> tuple[list[KnowledgeNodeSearchRead], int]:
    """Search canonical knowledge roots and entities without leaving tenant scope."""
    escaped_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped_query}%"
    entity_filters = [
        Entity.organization_id == organization_id,
        select(KnowledgeObject.id).where(KnowledgeObject.id == Entity.knowledge_object_id,
                                         KnowledgeObject.organization_id == organization_id,
                                         KnowledgeObject.owner_user_id == user_id).exists(),
        Entity.merged_into_entity_id.is_(None),
        or_(Entity.canonical_name.ilike(pattern, escape="\\"), Entity.aliases.cast(String).ilike(pattern, escape="\\")),
    ]
    knowledge_filters = [
        KnowledgeObject.organization_id == organization_id,
        KnowledgeObject.owner_user_id == user_id,
        KnowledgeObject.canonical_name.ilike(pattern, escape="\\"),
    ]
    if topic_ids is not None:
        entity_filters.append(Entity.knowledge_object_id.in_(topic_ids))
        knowledge_filters.append(KnowledgeObject.id.in_(topic_ids))
    if node_type == GraphNodeType.ENTITY:
        knowledge_filters.append(False)
    elif node_type == GraphNodeType.KNOWLEDGE_OBJECT:
        entity_filters.append(False)

    entity_rows = select(
        literal(GraphNodeType.ENTITY.value).label("node_type"),
        Entity.id.label("node_id"),
        Entity.canonical_name.label("canonical_name"),
        Entity.entity_type.label("subtype"),
        Entity.knowledge_object_id.label("parent_knowledge_object_id"),
        Entity.language.label("language"),
        case(
            (Entity.canonical_name.ilike(escaped_query, escape="\\"), 0),
            (Entity.canonical_name.ilike(f"{escaped_query}%", escape="\\"), 1),
            else_=2,
        ).label("rank"),
    ).where(*entity_filters)
    knowledge_rows = select(
        literal(GraphNodeType.KNOWLEDGE_OBJECT.value).label("node_type"),
        KnowledgeObject.id.label("node_id"),
        KnowledgeObject.canonical_name.label("canonical_name"),
        KnowledgeObject.object_type.label("subtype"),
        literal(None, type_=KnowledgeObject.__table__.c.id.type).label("parent_knowledge_object_id"),
        KnowledgeObject.language.label("language"),
        case(
            (KnowledgeObject.canonical_name.ilike(escaped_query, escape="\\"), 0),
            (KnowledgeObject.canonical_name.ilike(f"{escaped_query}%", escape="\\"), 1),
            else_=2,
        ).label("rank"),
    ).where(*knowledge_filters)
    matches = union_all(entity_rows, knowledge_rows).subquery("knowledge_node_matches")
    total = db.scalar(select(func.count()).select_from(matches)) or 0
    rows = db.execute(
        select(matches).order_by(matches.c.rank, func.lower(matches.c.canonical_name), matches.c.node_type, matches.c.node_id)
        .limit(limit).offset(offset)
    ).all()
    return [KnowledgeNodeSearchRead(
        node_type=GraphNodeType(row.node_type),
        node_id=row.node_id,
        canonical_name=row.canonical_name,
        subtype=row.subtype,
        parent_knowledge_object_id=row.parent_knowledge_object_id,
        language=row.language,
    ) for row in rows], int(total)


def get_owned_graph_view(db: Session, *, view_id: UUID, organization_id: UUID, user_id: UUID) -> GraphSavedView:
    view = db.scalar(select(GraphSavedView).where(
        GraphSavedView.id == view_id, GraphSavedView.organization_id == organization_id,
        GraphSavedView.created_by == user_id,
    ))
    if view is None:
        raise HTTPException(status_code=404, detail="Graph view not found")
    return view


def graph_view_claims(
    db: Session, *, view: GraphSavedView, topic_ids: list[UUID],
) -> tuple[dict[UUID, list[UUID]], int, bool]:
    """Resolve a bounded set of recorded graph projections in permitted chat topics."""
    nodes, total = search_knowledge_nodes(
        db, organization_id=view.organization_id, user_id=view.created_by, query=view.query, limit=25, offset=0,
        node_type=GraphNodeType(view.node_type) if view.node_type else None, topic_ids=topic_ids,
    )
    entity_ids = [node.node_id for node in nodes if node.node_type == GraphNodeType.ENTITY]
    root_ids = [node.node_id for node in nodes if node.node_type == GraphNodeType.KNOWLEDGE_OBJECT]
    rows = db.execute(select(Claim.knowledge_object_id, Claim.id).join(
        Relationship, Relationship.source_claim_id == Claim.id,
    ).where(
        Claim.organization_id == view.organization_id,
        Relationship.organization_id == view.organization_id,
        _relationship_visible_to_user(organization_id=view.organization_id, user_id=view.created_by),
        Claim.knowledge_object_id.in_(topic_ids),
        Relationship.status.in_([RelationshipStatus.ACTIVE, RelationshipStatus.DISPUTED]),
        or_(
            Claim.knowledge_object_id.in_(root_ids),
            (Relationship.subject_type == GraphNodeType.ENTITY) & Relationship.subject_id.in_(entity_ids),
            (Relationship.object_type == GraphNodeType.ENTITY) & Relationship.object_id.in_(entity_ids),
        ),
    ).order_by(Claim.created_at.desc(), Claim.id).limit(101)).all()
    by_topic: dict[UUID, list[UUID]] = {}
    for topic_id, claim_id in rows[:100]:
        by_topic.setdefault(topic_id, []).append(claim_id)
    return by_topic, len(nodes), total > len(nodes) or len(rows) > 100


def get_knowledge_neighborhood(
    db: Session, *, organization_id: UUID, user_id: UUID, node_type: GraphNodeType, node_id: UUID,
    limit: int, offset: int,
) -> KnowledgeNeighborhoodRead:
    """Return one bounded page of typed direct neighbors inside one tenant."""
    root_model = _NODE_TYPE_TO_MODEL[node_type]
    _resolve_and_check_node(db, node_type=node_type, node_id=node_id,
                            organization_id=organization_id, user_id=user_id)
    root_record = db.execute(select(root_model).where(
        root_model.id == node_id, root_model.organization_id == organization_id
    )).scalar_one()
    if node_type == GraphNodeType.ENTITY and root_record.merged_into_entity_id is not None:
        from app.services.entity_service import resolve_entity_redirect
        target_id = resolve_entity_redirect(
            db, entity_id=root_record.merged_into_entity_id, organization_id=organization_id,
        )
        raise HTTPException(status_code=409, detail={
            "message": "Entity was merged",
            "merged_into_entity_id": str(target_id or root_record.merged_into_entity_id),
        })

    root = KnowledgeNodeSearchRead(
        node_type=node_type, node_id=root_record.id, canonical_name=root_record.canonical_name,
        subtype=(root_record.entity_type if node_type == GraphNodeType.ENTITY else root_record.object_type),
        parent_knowledge_object_id=(root_record.knowledge_object_id if node_type == GraphNodeType.ENTITY else None),
        language=root_record.language,
    )
    match = or_(
        (Relationship.subject_type == node_type) & (Relationship.subject_id == node_id),
        (Relationship.object_type == node_type) & (Relationship.object_id == node_id),
    )
    visible = _relationship_visible_to_user(organization_id=organization_id, user_id=user_id)
    total = int(db.scalar(select(func.count()).select_from(Relationship).where(visible, match)) or 0)
    edges = db.scalars(
        select(Relationship).where(visible, match)
        .order_by(Relationship.id).limit(limit).offset(offset)
    ).all()
    refs = {(edge.subject_type, edge.subject_id) for edge in edges}
    refs.update((edge.object_type, edge.object_id) for edge in edges)
    refs.discard((node_type, node_id))
    entity_ids = [ref_id for ref_type, ref_id in refs if ref_type == GraphNodeType.ENTITY]
    knowledge_ids = [ref_id for ref_type, ref_id in refs if ref_type == GraphNodeType.KNOWLEDGE_OBJECT]
    entity_records = db.scalars(select(Entity).join(KnowledgeObject, KnowledgeObject.id == Entity.knowledge_object_id).where(
        Entity.organization_id == organization_id, Entity.id.in_(entity_ids),
        KnowledgeObject.owner_user_id == user_id,
        Entity.merged_into_entity_id.is_(None),
    )).all() if entity_ids else []
    knowledge_records = db.scalars(select(KnowledgeObject).where(
        KnowledgeObject.organization_id == organization_id, KnowledgeObject.owner_user_id == user_id,
        KnowledgeObject.id.in_(knowledge_ids),
    )).all() if knowledge_ids else []
    nodes = [KnowledgeNodeSearchRead(
        node_type=GraphNodeType.ENTITY, node_id=entity.id, canonical_name=entity.canonical_name,
        subtype=entity.entity_type, parent_knowledge_object_id=entity.knowledge_object_id,
        language=entity.language,
    ) for entity in entity_records]
    nodes.extend(KnowledgeNodeSearchRead(
        node_type=GraphNodeType.KNOWLEDGE_OBJECT, node_id=knowledge.id,
        canonical_name=knowledge.canonical_name, subtype=knowledge.object_type,
        parent_knowledge_object_id=None, language=knowledge.language,
    ) for knowledge in knowledge_records)
    nodes.sort(key=lambda node: (node.canonical_name.casefold(), node.node_type.value, str(node.node_id)))
    return KnowledgeNeighborhoodRead(
        root=root, nodes=nodes, relationships=[RelationshipRead.model_validate(edge) for edge in edges],
        total=total, limit=limit, offset=offset,
    )


def get_graph_audit_summary(db: Session, *, organization_id: UUID, user_id: UUID) -> KnowledgeGraphAuditSummaryRead:
    """Return transparent inventory counts for this user's private graph."""
    visible = _relationship_visible_to_user(organization_id=organization_id, user_id=user_id)
    total = int(db.scalar(select(func.count(Relationship.id)).where(visible)) or 0)
    statuses = dict(db.execute(
        select(Relationship.status, func.count(Relationship.id))
        .where(visible)
        .group_by(Relationship.status)
    ).all())
    without_source = int(db.scalar(select(func.count(Relationship.id)).where(
        visible,
        Relationship.source_id.is_(None),
    )) or 0)
    evidence_links = _relationship_evidence_rollup_query(
        organization_id=organization_id, user_id=user_id,
    )
    with_evidence = int(db.scalar(
        select(func.count(func.distinct(evidence_links.c.relationship_id))).select_from(evidence_links)
    ) or 0)
    link_counts = dict(db.execute(
        select(evidence_links.c.relation, func.count())
        .select_from(evidence_links)
        .group_by(evidence_links.c.relation)
    ).all())
    return KnowledgeGraphAuditSummaryRead(
        total_relationships=total,
        recorded_relationships=int(statuses.get(RelationshipStatus.ACTIVE, 0)),
        disputed_relationships=int(statuses.get(RelationshipStatus.DISPUTED, 0)),
        superseded_relationships=int(statuses.get(RelationshipStatus.DEPRECATED, 0)),
        without_source_reference=without_source,
        relationships_with_evidence=with_evidence,
        relationships_without_evidence=total - with_evidence,
        supporting_evidence_links=int(link_counts.get(EvidenceRelation.SUPPORTS, 0)),
        contradicting_evidence_links=int(link_counts.get(EvidenceRelation.CONTRADICTS, 0)),
        mixed_evidence_links=int(link_counts.get(EvidenceRelation.MIXED, 0)),
        neutral_evidence_links=int(link_counts.get(EvidenceRelation.NEUTRAL, 0)),
    )


def _resolve_and_check_node(
    db: Session, *, node_type: GraphNodeType, node_id: UUID, organization_id: UUID,
    user_id: UUID,
) -> None:
    if node_type == GraphNodeType.ENTITY:
        node = db.execute(select(Entity).join(KnowledgeObject, KnowledgeObject.id == Entity.knowledge_object_id).where(
            Entity.id == node_id, Entity.organization_id == organization_id,
            KnowledgeObject.organization_id == organization_id, KnowledgeObject.owner_user_id == user_id,
        )).scalar_one_or_none()
        if node is None:
            raise HTTPException(status_code=404, detail=f"{node_type.value} not found")
    else:
        node = db.execute(select(KnowledgeObject).where(
            KnowledgeObject.id == node_id, KnowledgeObject.organization_id == organization_id,
            KnowledgeObject.owner_user_id == user_id,
        )).scalar_one_or_none()
        if node is None:
            raise HTTPException(status_code=404, detail=f"{node_type.value} not found")
    if node_type == GraphNodeType.ENTITY and node.merged_into_entity_id is not None:
        from app.services.entity_service import resolve_entity_redirect
        target_id = resolve_entity_redirect(
            db, entity_id=node.merged_into_entity_id, organization_id=organization_id,
        )
        raise HTTPException(status_code=409, detail={
            "message": "Entity was merged",
            "merged_into_entity_id": str(target_id or node.merged_into_entity_id),
        })


def list_relationships(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    subject_id: UUID | None,
    object_id: UUID | None,
    source_claim_id: UUID | None = None,
    sort: SortParams | None = None,
    limit: int,
    offset: int,
) -> tuple[list[Relationship], int]:
    base = select(Relationship).where(_relationship_visible_to_user(
        organization_id=organization_id, user_id=user_id,
    ))
    if subject_id:
        base = base.where(Relationship.subject_id == subject_id)
    if object_id:
        base = base.where(Relationship.object_id == object_id)
    if source_claim_id:
        base = base.where(Relationship.source_claim_id == source_claim_id)

    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(apply_sort(base, Relationship, sort, "created_at", SortDirection.DESC).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return list(rows), total


def list_relationships_for_node(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    node_id: UUID,
    node_type: GraphNodeType,
    sort: SortParams | None = None,
    limit: int,
    offset: int,
) -> tuple[list[Relationship], int]:
    """All relationships where the typed node is EITHER the subject or
    the object, as a single query with an OR condition.

    Fixes a Phase 2 review finding: the previous implementation behind
    GET /knowledge/{id}/relations ran `list_relationships` twice (once
    filtered by subject_id, once by object_id), applied limit/offset to
    EACH call independently, and only merged + deduplicated the two
    already-paginated pages afterwards in Python. That broke both the
    total count (subject_total + object_total double-counts a
    self-loop edge where subject_id == object_id == node_id) and the
    limit/offset contract (page 2 of the combined set has no relation to
    "skip `offset` rows of the true combined set"). A single OR query
    counted and paginated once has neither problem: a self-loop row
    matches the OR condition once and is returned once, and
    limit/offset apply to the real result set.
    """
    base = select(Relationship).where(
        _relationship_visible_to_user(organization_id=organization_id, user_id=user_id),
        or_(
            (Relationship.subject_type == node_type) & (Relationship.subject_id == node_id),
            (Relationship.object_type == node_type) & (Relationship.object_id == node_id),
        ),
    )
    total = db.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = (
        db.execute(apply_sort(base, Relationship, sort, "created_at", SortDirection.DESC).limit(limit).offset(offset))
        .scalars()
        .all()
    )
    return list(rows), total


def find_knowledge_paths(
    db: Session, *, organization_id: UUID, user_id: UUID, source_type: GraphNodeType, source_id: UUID,
    target_type: GraphNodeType, target_id: UUID, max_depth: int, max_paths: int = 5,
) -> list[KnowledgePathRead]:
    """Find bounded simple paths across tenant-owned typed relationship edges.

    Edges may be traversed in either direction, but returned steps retain the
    traversal orientation and original predicate. This is navigation only;
    it does not assert that a path establishes causality.
    """
    _resolve_and_check_node(db, node_type=source_type, node_id=source_id,
                            organization_id=organization_id, user_id=user_id)
    _resolve_and_check_node(db, node_type=target_type, node_id=target_id,
                            organization_id=organization_id, user_id=user_id)
    if source_type == target_type and source_id == target_id:
        return [KnowledgePathRead(nodes=[KnowledgePathNode(node_type=source_type, node_id=source_id)], steps=[], length=0)]

    start = (source_type, source_id)
    goal = (target_type, target_id)
    queue = deque([([start], [])])
    found: list[tuple[list[tuple[GraphNodeType, UUID]], list[Relationship]]] = []
    examined_edges = 0
    while queue and len(found) < max_paths:
        nodes, edges = queue.popleft()
        if len(edges) >= max_depth:
            continue
        current_type, current_id = nodes[-1]
        adjacent = db.scalars(
            select(Relationship).where(
                _relationship_visible_to_user(organization_id=organization_id, user_id=user_id),
                or_(
                    (Relationship.subject_type == current_type) & (Relationship.subject_id == current_id),
                    (Relationship.object_type == current_type) & (Relationship.object_id == current_id),
                ),
            ).order_by(Relationship.id).limit(501)
        ).all()
        if len(adjacent) > 500:
            raise HTTPException(status_code=422, detail="Node degree exceeds the path-search limit; narrow the graph scope")
        examined_edges += len(adjacent)
        if examined_edges > 5000:
            raise HTTPException(status_code=422, detail="Path search reached its work limit; narrow the graph scope")
        for edge in adjacent:
            if edge.subject_type == current_type and edge.subject_id == current_id:
                next_node = (edge.object_type, edge.object_id)
            else:
                next_node = (edge.subject_type, edge.subject_id)
            if next_node in nodes:
                continue
            next_nodes, next_edges = nodes + [next_node], edges + [edge]
            if next_node == goal:
                found.append((next_nodes, next_edges))
                if len(found) >= max_paths:
                    break
            else:
                queue.append((next_nodes, next_edges))

    relationship_ids = {edge.id for _, edges in found for edge in edges}
    evidence_counts: dict[UUID, tuple[int, int, int]] = {}
    if relationship_ids:
        evidence_links = _relationship_evidence_rollup_query(
            organization_id=organization_id, user_id=user_id,
            relationship_ids=relationship_ids,
        )
        counts = db.execute(
            select(
                evidence_links.c.relationship_id,
                func.count(),
                func.sum(case((evidence_links.c.relation == EvidenceRelation.SUPPORTS, 1), else_=0)),
                func.sum(case((evidence_links.c.relation == EvidenceRelation.CONTRADICTS, 1), else_=0)),
            ).select_from(evidence_links).group_by(evidence_links.c.relationship_id)
        ).all()
        evidence_counts = {rid: (int(total), int(supports or 0), int(opposes or 0))
                           for rid, total, supports, opposes in counts}

    results = []
    for nodes, edges in found:
        steps = []
        for index, edge in enumerate(edges):
            src_type, src_id = nodes[index]
            forward = edge.subject_type == src_type and edge.subject_id == src_id
            total, supports, opposes = evidence_counts.get(edge.id, (0, 0, 0))
            steps.append(KnowledgePathStep(
                relationship_id=edge.id,
                traversal_direction="forward" if forward else "reverse",
                source=KnowledgePathNode(node_type=edge.subject_type, node_id=edge.subject_id),
                predicate=edge.predicate,
                target=KnowledgePathNode(node_type=edge.object_type, node_id=edge.object_id),
                status=edge.status,
                origin=edge.origin,
                validation_status=edge.validation_status,
                source_claim_id=edge.source_claim_id,
                confidence=float(edge.confidence) if edge.confidence is not None else None,
                evidence_count=total, supporting_count=supports, opposing_count=opposes,
            ))
        results.append(KnowledgePathRead(
            nodes=[KnowledgePathNode(node_type=node_type, node_id=node_id) for node_type, node_id in nodes],
            steps=steps, length=len(steps),
        ))
    return results


def get_relationship_or_404(
    db: Session, *, relationship_id: UUID, organization_id: UUID, user_id: UUID,
) -> Relationship:
    relationship = db.execute(select(Relationship).where(
        Relationship.id == relationship_id,
        _relationship_visible_to_user(organization_id=organization_id, user_id=user_id),
    )).scalar_one_or_none()
    if relationship is None:
        raise HTTPException(status_code=404, detail="Relationship not found")
    return relationship


def _record_relationship_review(
    db: Session,
    *,
    relationship: Relationship,
    to_status: RelationshipValidationStatus,
    actor_user_id: UUID | None,
    notes: str | None,
    action: str = "relationship.reviewed",
) -> RelationshipReviewEvent:
    from_status = relationship.validation_status
    relationship.validation_status = to_status
    event = RelationshipReviewEvent(
        organization_id=relationship.organization_id,
        relationship_id=relationship.id,
        from_status=from_status,
        to_status=to_status,
        actor_user_id=actor_user_id,
        notes=notes,
    )
    db.add(event)
    db.flush()
    record_audit_log(
        db,
        organization_id=relationship.organization_id,
        user_id=actor_user_id,
        action=action,
        resource_type="relationship_review_event",
        resource_id=event.id,
        old_value={"validation_status": from_status.value},
        new_value={"validation_status": to_status.value, "relationship_id": str(relationship.id)},
    )
    return event


def _reopen_relationship_validation(
    db: Session, *, relationship: Relationship, actor_user_id: UUID | None, notes: str,
) -> RelationshipReviewEvent | None:
    if relationship.validation_status != RelationshipValidationStatus.VALIDATED:
        return None
    return _record_relationship_review(
        db,
        relationship=relationship,
        to_status=RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
        actor_user_id=actor_user_id,
        notes=notes,
        action="relationship.review.reopened",
    )


def sync_relationship_from_claim(
    db: Session,
    *,
    claim: Claim,
    actor_user_id: UUID | None,
    origin: RelationshipOrigin | None = None,
) -> Relationship | None:
    """Keep the graph projection of a structured Claim traceable and current.

    Only Entity-to-Entity claims with a registered, compatible predicate are
    projected. Literal Claims and predicates outside the graph vocabulary stay
    first-class Claims without producing a graph edge. The Claim remains the
    source of truth for this one-to-one projection and its evidence links.
    """
    owner_user_id = db.scalar(select(KnowledgeObject.owner_user_id).where(
        KnowledgeObject.id == claim.knowledge_object_id,
        KnowledgeObject.organization_id == claim.organization_id,
    ))
    if owner_user_id is None or (actor_user_id is not None and actor_user_id != owner_user_id):
        raise HTTPException(status_code=404, detail="Knowledge object not found")
    edge = db.scalar(
        select(Relationship)
        .where(
            Relationship.source_claim_id == claim.id,
            Relationship.organization_id == claim.organization_id,
        )
        .with_for_update()
    )
    if edge is not None:
        if edge.owner_user_id not in (None, owner_user_id):
            raise HTTPException(status_code=404, detail="Relationship not found")
        edge.owner_user_id = owner_user_id

    representable = claim.object_entity_id is not None and validate_relationship_endpoints(
        claim.predicate,
        GraphNodeType.ENTITY,
        claim.subject_entity_id,
        GraphNodeType.ENTITY,
        claim.object_entity_id,
    ) is None

    if not representable:
        if edge is None:
            return None
        old_status = edge.status
        old_validation_status = edge.validation_status
        edge.status = RelationshipStatus.DEPRECATED
        if edge.validation_status != RelationshipValidationStatus.SUPERSEDED:
            _record_relationship_review(
                db,
                relationship=edge,
                to_status=RelationshipValidationStatus.SUPERSEDED,
                actor_user_id=actor_user_id,
                notes=f"Source Claim {claim.id} no longer has a graph-compatible Entity-to-Entity assertion.",
                action="relationship.claim_projection_retired",
            )
        if old_status != edge.status or old_validation_status != edge.validation_status:
            record_audit_log(
                db,
                organization_id=claim.organization_id,
                user_id=actor_user_id,
                action="relationship.claim_projection_retired",
                resource_type="relationship",
                resource_id=edge.id,
                old_value={"status": old_status.value, "validation_status": old_validation_status.value},
                new_value={"status": edge.status.value, "validation_status": edge.validation_status.value,
                           "source_claim_id": str(claim.id)},
            )
        return edge

    assert claim.object_entity_id is not None
    _resolve_and_check_node(
        db, node_type=GraphNodeType.ENTITY, node_id=claim.subject_entity_id,
        organization_id=claim.organization_id, user_id=owner_user_id,
    )
    _resolve_and_check_node(
        db, node_type=GraphNodeType.ENTITY, node_id=claim.object_entity_id,
        organization_id=claim.organization_id, user_id=owner_user_id,
    )

    def has_visible_duplicate(exclude_id: UUID | None) -> bool:
        duplicate_query = select(Relationship.id).where(
            Relationship.organization_id == claim.organization_id,
            Relationship.subject_type == GraphNodeType.ENTITY,
            Relationship.subject_id == claim.subject_entity_id,
            Relationship.predicate == claim.predicate,
            Relationship.object_type == GraphNodeType.ENTITY,
            Relationship.object_id == claim.object_entity_id,
            Relationship.status != RelationshipStatus.DEPRECATED,
            Relationship.validation_status.notin_((
                RelationshipValidationStatus.REJECTED,
                RelationshipValidationStatus.SUPERSEDED,
            )),
        )
        if exclude_id is not None:
            duplicate_query = duplicate_query.where(Relationship.id != exclude_id)
        return db.scalar(duplicate_query.limit(1)) is not None

    duplicate = has_visible_duplicate(edge.id if edge is not None else None)
    initial_relation_status = (
        RelationshipStatus.DISPUTED if claim.status == ClaimStatus.DISPUTED
        else RelationshipStatus.DEPRECATED
        if claim.status in (ClaimStatus.REJECTED, ClaimStatus.DEPRECATED)
        else RelationshipStatus.ACTIVE
    )
    initial_validation_status = (
        RelationshipValidationStatus.REJECTED
        if claim.status in (ClaimStatus.REJECTED, ClaimStatus.DEPRECATED)
        else RelationshipValidationStatus.RECONCILIATION_REQUIRED
        if duplicate
        else RelationshipValidationStatus.CANDIDATE
        if claim.status in (ClaimStatus.DRAFT, ClaimStatus.PENDING_REVIEW)
        else RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED
    )

    if edge is None:
        edge_origin = origin or claim.relationship_origin
        if edge_origin is None:
            if claim.source_generated:
                # A legacy generated Claim with unknown origin remains intact
                # but is not projected until provenance is supplied.
                return None
            edge_origin = RelationshipOrigin.USER_ASSERTED
        edge = Relationship(
            organization_id=claim.organization_id,
            owner_user_id=owner_user_id,
            subject_type=GraphNodeType.ENTITY,
            subject_id=claim.subject_entity_id,
            predicate=claim.predicate,
            object_type=GraphNodeType.ENTITY,
            object_id=claim.object_entity_id,
            confidence=claim.confidence,
            source_claim_id=claim.id,
            status=initial_relation_status,
            origin=edge_origin,
            validation_status=initial_validation_status,
        )
        db.add(edge)
        db.flush()
        record_audit_log(
            db,
            organization_id=claim.organization_id,
            user_id=actor_user_id,
            action="relationship.created_from_claim",
            resource_type="relationship",
            resource_id=edge.id,
            new_value={
                "source_claim_id": str(claim.id),
                "predicate": edge.predicate,
                "subject_id": str(edge.subject_id),
                "object_id": str(edge.object_id),
                "origin": edge.origin.value,
                "validation_status": edge.validation_status.value,
                "duplicate_candidate": duplicate,
            },
        )
        return edge

    old_projection = (edge.subject_id, edge.predicate, edge.object_id, edge.confidence)
    new_projection = (claim.subject_entity_id, claim.predicate, claim.object_entity_id, claim.confidence)
    projection_changed = old_projection != new_projection
    was_retired = edge.validation_status == RelationshipValidationStatus.SUPERSEDED
    if projection_changed:
        edge.subject_type = GraphNodeType.ENTITY
        edge.subject_id = claim.subject_entity_id
        edge.predicate = claim.predicate
        edge.object_type = GraphNodeType.ENTITY
        edge.object_id = claim.object_entity_id
        edge.confidence = claim.confidence

    if projection_changed or was_retired:
        target_validation_status = (
            RelationshipValidationStatus.RECONCILIATION_REQUIRED
            if duplicate
            else RelationshipValidationStatus.CANDIDATE
            if claim.status in (ClaimStatus.DRAFT, ClaimStatus.PENDING_REVIEW)
            else RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED
        )
        if edge.validation_status != target_validation_status:
            _record_relationship_review(
                db,
                relationship=edge,
                to_status=target_validation_status,
                actor_user_id=actor_user_id,
                notes=f"Source Claim {claim.id} changed; the graph projection needs renewed review.",
                action="relationship.claim_projection_changed",
            )
        if was_retired:
            edge.status = RelationshipStatus.ACTIVE
        record_audit_log(
            db,
            organization_id=claim.organization_id,
            user_id=actor_user_id,
            action="relationship.claim_projection_changed",
            resource_type="relationship",
            resource_id=edge.id,
            old_value={"subject_id": str(old_projection[0]), "predicate": old_projection[1],
                       "object_id": str(old_projection[2]), "confidence": old_projection[3]},
            new_value={"source_claim_id": str(claim.id), "subject_id": str(edge.subject_id),
                       "predicate": edge.predicate, "object_id": str(edge.object_id),
                       "confidence": edge.confidence, "validation_status": edge.validation_status.value,
                       "duplicate_candidate": duplicate},
        )

    elif (
        claim.status == ClaimStatus.APPROVED
        and edge.validation_status == RelationshipValidationStatus.CANDIDATE
    ):
        _record_relationship_review(
            db,
            relationship=edge,
            to_status=RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
            actor_user_id=actor_user_id,
            notes=f"Source Claim {claim.id} was approved; supporting evidence can now be reviewed for the graph projection.",
            action="relationship.claim_approved",
        )

    if claim.status in (ClaimStatus.REJECTED, ClaimStatus.DEPRECATED):
        edge.status = RelationshipStatus.DEPRECATED
        if edge.validation_status != RelationshipValidationStatus.REJECTED:
            _record_relationship_review(
                db,
                relationship=edge,
                to_status=RelationshipValidationStatus.REJECTED,
                actor_user_id=actor_user_id,
                notes=f"Source Claim {claim.id} was rejected or deprecated by human review.",
                action="relationship.source_claim_rejected",
            )
    elif claim.status == ClaimStatus.DISPUTED:
        edge.status = RelationshipStatus.DISPUTED
        _reopen_relationship_validation(
            db,
            relationship=edge,
            actor_user_id=actor_user_id,
            notes=f"Source Claim {claim.id} became disputed; renewed relationship review is required.",
        )
    return edge


def list_relationship_reviews(
    db: Session, *, relationship_id: UUID, organization_id: UUID, user_id: UUID, limit: int, offset: int,
) -> tuple[list[RelationshipReviewEvent], int]:
    get_relationship_or_404(db, relationship_id=relationship_id, organization_id=organization_id, user_id=user_id)
    base = select(RelationshipReviewEvent).where(
        RelationshipReviewEvent.relationship_id == relationship_id,
        RelationshipReviewEvent.organization_id == organization_id,
    )
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(
        base.order_by(RelationshipReviewEvent.created_at.desc(), RelationshipReviewEvent.id.desc())
        .limit(limit).offset(offset)
    ).all()
    return list(rows), total


def create_relationship_review(
    db: Session,
    *,
    relationship_id: UUID,
    organization_id: UUID,
    to_status: RelationshipValidationStatus,
    notes: str | None,
    actor_user_id: UUID,
) -> RelationshipReviewEvent:
    relationship = db.scalar(select(Relationship).where(
        Relationship.id == relationship_id,
        _relationship_visible_to_user(organization_id=organization_id, user_id=actor_user_id),
    ).with_for_update())
    if relationship is None:
        raise HTTPException(status_code=404, detail="Relationship not found")
    from app.services import knowledge_graph_version_service as graph_versions

    before = graph_versions.snapshot_relationship(relationship)

    allowed = _REVIEW_TRANSITIONS[relationship.validation_status]
    if to_status not in allowed:
        raise HTTPException(
            status_code=409,
            detail=f"Relationship review cannot move from {relationship.validation_status.value} to {to_status.value}",
        )
    if not notes:
        raise HTTPException(status_code=422, detail="A review note is required for every relationship review transition")

    if to_status == RelationshipValidationStatus.VALIDATED:
        source_claim = None
        if relationship.source_claim_id is not None:
            source_claim = db.scalar(
                select(Claim).where(
                    Claim.id == relationship.source_claim_id,
                    Claim.organization_id == organization_id,
                )
            )
            if source_claim is None or source_claim.status != ClaimStatus.APPROVED or not source_claim.human_reviewed:
                raise HTTPException(
                    status_code=422,
                    detail="A Claim-derived relationship can be validated only after its source Claim is approved and human-reviewed",
                )

        verified_support = db.scalar(
            select(RelationshipEvidence.id)
            .join(Evidence, Evidence.id == RelationshipEvidence.evidence_id)
            .where(
                RelationshipEvidence.relationship_id == relationship.id,
                RelationshipEvidence.organization_id == organization_id,
                RelationshipEvidence.relation == EvidenceRelation.SUPPORTS,
                Evidence.organization_id == organization_id,
                Evidence.status == EvidenceStatus.VERIFIED,
                Evidence.human_reviewed.is_(True),
            )
            .limit(1)
        )
        if verified_support is None and relationship.source_claim_id is not None:
            verified_support = db.scalar(
                select(ClaimEvidence.id)
                .join(Evidence, Evidence.id == ClaimEvidence.evidence_id)
                .where(
                    ClaimEvidence.claim_id == relationship.source_claim_id,
                    ClaimEvidence.organization_id == organization_id,
                    ClaimEvidence.relation == EvidenceRelation.SUPPORTS,
                    Evidence.organization_id == organization_id,
                    Evidence.status == EvidenceStatus.VERIFIED,
                    Evidence.human_reviewed.is_(True),
                )
                .limit(1)
            )
        if verified_support is None:
            raise HTTPException(
                status_code=422,
                detail="Validation requires linked supporting evidence that is verified and human-reviewed",
            )

    event = _record_relationship_review(
        db,
        relationship=relationship,
        to_status=to_status,
        actor_user_id=actor_user_id,
        notes=notes,
    )
    _record_graph_change(db, relationship=relationship, before=before, actor_user_id=actor_user_id,
                         summary="Relationship review status changed")
    db.commit()
    db.refresh(event)
    return event


def reopen_validated_relationships_for_evidence_change(
    db: Session,
    *,
    evidence_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID,
    reason: str,
) -> int:
    """Reopen every validated edge whose linked evidence record changed."""
    direct_ids = set(db.scalars(
        select(Relationship.id)
        .join(RelationshipEvidence, RelationshipEvidence.relationship_id == Relationship.id)
        .where(
            RelationshipEvidence.evidence_id == evidence_id,
            RelationshipEvidence.organization_id == organization_id,
            Relationship.organization_id == organization_id,
            Relationship.owner_user_id == actor_user_id,
            Relationship.validation_status == RelationshipValidationStatus.VALIDATED,
        )
    ).all())
    claim_ids = set(db.scalars(
        select(Relationship.id)
        .join(ClaimEvidence, ClaimEvidence.claim_id == Relationship.source_claim_id)
        .where(
            ClaimEvidence.evidence_id == evidence_id,
            ClaimEvidence.organization_id == organization_id,
            Relationship.organization_id == organization_id,
            Relationship.owner_user_id == actor_user_id,
            Relationship.validation_status == RelationshipValidationStatus.VALIDATED,
        )
    ).all())
    reopened = 0
    for relationship_id in direct_ids | claim_ids:
        relationship = db.scalar(
            select(Relationship).where(
                Relationship.id == relationship_id,
                Relationship.organization_id == organization_id,
                Relationship.owner_user_id == actor_user_id,
                Relationship.validation_status == RelationshipValidationStatus.VALIDATED,
            ).with_for_update().execution_options(populate_existing=True)
        )
        if relationship is None:
            continue
        from app.services import knowledge_graph_version_service as graph_versions

        before = graph_versions.snapshot_relationship(relationship)
        _reopen_relationship_validation(
            db, relationship=relationship, actor_user_id=actor_user_id, notes=reason,
        )
        _record_graph_change(db, relationship=relationship, before=before, actor_user_id=actor_user_id,
                             summary="Evidence change reopened relationship review")
        reopened += 1
    return reopened


def reopen_validated_relationships_for_claim_change(
    db: Session,
    *,
    claim_id: UUID,
    organization_id: UUID,
    actor_user_id: UUID | None,
    reason: str,
) -> int:
    """Reopen a validated graph projection when its ClaimEvidence links change."""
    claim_owner = select(KnowledgeObject.owner_user_id).join(
        Claim, Claim.knowledge_object_id == KnowledgeObject.id,
    ).where(
        Claim.id == claim_id,
        Claim.organization_id == organization_id,
        KnowledgeObject.organization_id == organization_id,
    ).scalar_subquery()
    relationships = db.scalars(
        select(Relationship)
        .where(
            Relationship.source_claim_id == claim_id,
            Relationship.organization_id == organization_id,
            Relationship.owner_user_id == (actor_user_id if actor_user_id is not None else claim_owner),
            Relationship.validation_status == RelationshipValidationStatus.VALIDATED,
        )
        .with_for_update()
    ).all()
    for relationship in relationships:
        _reopen_relationship_validation(
            db, relationship=relationship, actor_user_id=actor_user_id, notes=reason,
        )
    return len(relationships)


def list_relationship_evidence(
    db: Session, *, relationship_id: UUID, organization_id: UUID, user_id: UUID, limit: int, offset: int,
) -> tuple[list[RelationshipEvidence], int]:
    get_relationship_or_404(db, relationship_id=relationship_id, organization_id=organization_id, user_id=user_id)
    base = select(RelationshipEvidence).join(Evidence, Evidence.id == RelationshipEvidence.evidence_id).join(
        Source, Source.id == Evidence.source_id
    ).where(RelationshipEvidence.relationship_id == relationship_id,
            RelationshipEvidence.organization_id == organization_id, Source.owner_user_id == user_id)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(RelationshipEvidence.created_at.desc(), RelationshipEvidence.id).limit(limit).offset(offset)).all()
    return list(rows), total


def attach_relationship_evidence(
    db: Session, *, relationship_id: UUID, evidence_id: UUID,
    organization_id: UUID, relation: EvidenceRelation, notes: str | None, actor_user_id: UUID,
) -> RelationshipEvidence:
    relationship = get_relationship_or_404(db, relationship_id=relationship_id, organization_id=organization_id,
                                           user_id=actor_user_id)
    evidence = get_evidence_or_404(
        db, evidence_id=evidence_id, organization_id=organization_id, user_id=actor_user_id,
    )
    source_owner = db.scalar(select(Source.owner_user_id).where(
        Source.id == evidence.source_id, Source.organization_id == organization_id
    ))
    if source_owner != actor_user_id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    from app.services import knowledge_graph_version_service as graph_versions

    relationship_before = graph_versions.snapshot_relationship(relationship)
    topic_ids_before = graph_versions.relationship_topic_ids(db, relationship)
    evidence_before = {
        topic_id: (graph_versions.snapshot_evidence(evidence)
                   if graph_versions.evidence_is_in_topic(db, evidence_id=evidence.id, knowledge_object_id=topic_id)
                   else None)
        for topic_id in topic_ids_before
    }
    existing = db.scalar(select(RelationshipEvidence.id).where(
        RelationshipEvidence.relationship_id == relationship_id,
        RelationshipEvidence.evidence_id == evidence_id,
    ))
    if existing:
        raise HTTPException(status_code=409, detail="Evidence is already linked to this relationship")
    _reopen_relationship_validation(
        db, relationship=relationship, actor_user_id=actor_user_id,
        notes="A supporting or opposing evidence link changed; renewed review is required.",
    )
    link = RelationshipEvidence(
        organization_id=organization_id, relationship_id=relationship_id,
        evidence_id=evidence_id, relation=relation, notes=notes,
    )
    db.add(link)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Evidence is already linked to this relationship") from None
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="relationship_evidence.created", resource_type="relationship_evidence", resource_id=link.id,
        new_value={"relationship_id": str(relationship_id), "evidence_id": str(evidence_id), "relation": relation.value},
    )
    _record_graph_change(
        db, relationship=relationship, before=relationship_before, actor_user_id=actor_user_id,
        summary="Relationship evidence attached",
        extra_changes=[graph_versions.change("relationship_evidence", link.id, None,
                                             graph_versions.snapshot_relationship_evidence(link))],
        extra_changes_by_topic={
            topic_id: [graph_versions.change("evidence", evidence.id, None,
                                             graph_versions.snapshot_evidence(evidence))]
            for topic_id in topic_ids_before if evidence_before[topic_id] is None
        },
    )
    db.commit()
    db.refresh(link)
    return link


def update_relationship_evidence(
    db: Session, *, relationship_id: UUID, link_id: UUID, organization_id: UUID,
    relation: EvidenceRelation | None, notes: str | None, notes_provided: bool, actor_user_id: UUID,
) -> RelationshipEvidence:
    relationship = get_relationship_or_404(db, relationship_id=relationship_id, organization_id=organization_id,
                                           user_id=actor_user_id)
    link = db.scalar(select(RelationshipEvidence).where(
        RelationshipEvidence.id == link_id, RelationshipEvidence.relationship_id == relationship_id,
        RelationshipEvidence.organization_id == organization_id,
    ).join(Evidence, Evidence.id == RelationshipEvidence.evidence_id).join(
        Source, Source.id == Evidence.source_id,
    ).where(Source.organization_id == organization_id, Source.owner_user_id == actor_user_id))
    if link is None:
        raise HTTPException(status_code=404, detail="Relationship evidence link not found")
    from app.services import knowledge_graph_version_service as graph_versions

    relationship_before = graph_versions.snapshot_relationship(relationship)
    link_before = graph_versions.snapshot_relationship_evidence(link)
    old_value = {"relation": link.relation.value, "notes": link.notes}
    changed = (relation is not None and relation != link.relation) or (notes_provided and notes != link.notes)
    if changed:
        _reopen_relationship_validation(
            db, relationship=relationship, actor_user_id=actor_user_id,
            notes="A supporting or opposing evidence link changed; renewed review is required.",
        )
    if relation is not None:
        link.relation = relation
    if notes_provided:
        link.notes = notes
    db.flush()
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="relationship_evidence.updated", resource_type="relationship_evidence", resource_id=link.id,
        old_value=old_value, new_value={"relation": link.relation.value, "notes": link.notes},
    )
    _record_graph_change(
        db, relationship=relationship, before=relationship_before, actor_user_id=actor_user_id,
        summary="Relationship evidence link updated",
        extra_changes=[graph_versions.change("relationship_evidence", link.id, link_before,
                                             graph_versions.snapshot_relationship_evidence(link))],
    )
    db.commit()
    db.refresh(link)
    return link


def detach_relationship_evidence(
    db: Session, *, relationship_id: UUID, link_id: UUID, organization_id: UUID, actor_user_id: UUID,
) -> None:
    relationship = get_relationship_or_404(db, relationship_id=relationship_id, organization_id=organization_id,
                                           user_id=actor_user_id)
    link = db.scalar(select(RelationshipEvidence).where(
        RelationshipEvidence.id == link_id,
        RelationshipEvidence.relationship_id == relationship_id,
        RelationshipEvidence.organization_id == organization_id,
    ).join(Evidence, Evidence.id == RelationshipEvidence.evidence_id).join(
        Source, Source.id == Evidence.source_id,
    ).where(Source.organization_id == organization_id, Source.owner_user_id == actor_user_id))
    if link is None:
        raise HTTPException(status_code=404, detail="Relationship evidence link not found")
    from app.services import knowledge_graph_version_service as graph_versions

    relationship_before = graph_versions.snapshot_relationship(relationship)
    link_before = graph_versions.snapshot_relationship_evidence(link)
    _reopen_relationship_validation(
        db, relationship=relationship, actor_user_id=actor_user_id,
        notes="A supporting or opposing evidence link changed; renewed review is required.",
    )
    record_audit_log(
        db, organization_id=organization_id, user_id=actor_user_id,
        action="relationship_evidence.deleted", resource_type="relationship_evidence", resource_id=link.id,
        old_value={"relationship_id": str(relationship_id), "evidence_id": str(link.evidence_id),
                   "relation": link.relation.value, "notes": link.notes},
    )
    db.delete(link)
    _record_graph_change(
        db, relationship=relationship, before=relationship_before, actor_user_id=actor_user_id,
        summary="Relationship evidence link removed",
        extra_changes=[graph_versions.change("relationship_evidence", link.id, link_before, None)],
    )
    db.commit()


def create_relationship(
    db: Session,
    *,
    organization_id: UUID,
    subject_type: GraphNodeType,
    subject_id: UUID,
    predicate: str,
    object_type: GraphNodeType,
    object_id: UUID,
    confidence: float | None,
    source_id: UUID | None,
    actor_user_id: UUID,
) -> Relationship:
    predicate_error = validate_relationship_endpoints(
        predicate, subject_type, subject_id, object_type, object_id,
    )
    if predicate_error:
        raise HTTPException(status_code=422, detail=predicate_error)
    _resolve_and_check_node(db, node_type=subject_type, node_id=subject_id,
                            organization_id=organization_id, user_id=actor_user_id)
    _resolve_and_check_node(db, node_type=object_type, node_id=object_id,
                            organization_id=organization_id, user_id=actor_user_id)
    if source_id is not None:
        source = db.execute(select(Source).where(
            Source.id == source_id, Source.organization_id == organization_id,
            Source.owner_user_id == actor_user_id,
        )).scalar_one_or_none()
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found")

    edge = Relationship(
        organization_id=organization_id,
        owner_user_id=actor_user_id,
        subject_type=subject_type,
        subject_id=subject_id,
        predicate=predicate,
        object_type=object_type,
        object_id=object_id,
        confidence=confidence,
        source_id=source_id,
        status=RelationshipStatus.ACTIVE,
        origin=RelationshipOrigin.USER_ASSERTED,
        validation_status=RelationshipValidationStatus.EVIDENCE_REVIEW_REQUIRED,
    )
    db.add(edge)
    db.flush()

    _record_graph_change(db, relationship=edge, before=None, actor_user_id=actor_user_id,
                         summary="Relationship created")

    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="relationship.created",
        resource_type="relationship",
        resource_id=edge.id,
        new_value={
            "predicate": edge.predicate,
            "subject_id": str(edge.subject_id),
            "object_id": str(edge.object_id),
            "origin": edge.origin.value,
            "validation_status": edge.validation_status.value,
        },
    )
    db.commit()
    db.refresh(edge)
    return edge


def update_relationship(
    db: Session,
    *,
    relationship: Relationship,
    confidence: float | None,
    status: RelationshipStatus | None,
    actor_user_id: UUID,
) -> Relationship:
    from app.services import knowledge_graph_version_service as graph_versions

    before = graph_versions.snapshot_relationship(relationship)
    old_value = {"status": relationship.status.value}

    if confidence is not None:
        relationship.confidence = confidence
    if status is not None:
        relationship.status = status

    db.flush()
    _record_graph_change(db, relationship=relationship, before=before, actor_user_id=actor_user_id,
                         summary="Relationship updated")
    record_audit_log(
        db,
        organization_id=relationship.organization_id,
        user_id=actor_user_id,
        action="relationship.updated",
        resource_type="relationship",
        resource_id=relationship.id,
        old_value=old_value,
        new_value={"status": relationship.status.value},
    )
    db.commit()
    db.refresh(relationship)
    return relationship
