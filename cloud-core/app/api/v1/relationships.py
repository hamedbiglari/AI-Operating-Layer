"""Relationship (graph edge) endpoints - tenant-scoped."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import select, func

from app.db.session import get_db
from app.graph.relationship_predicates import REGISTRY_VERSION, list_relationship_predicate_payloads
from app.models.enums import GraphNodeType, KNOWLEDGE_EDITOR_ROLES
from app.models.relationship import Relationship
from app.models.graph_saved_view import GraphSavedView
from app.models.user import User
from app.schemas.common import Page, PaginationParams, SortParams
from app.schemas.relationship import (
    KnowledgeGraphAuditSummaryRead,
    KnowledgeNeighborhoodRead,
    KnowledgeNodeSearchRead,
    KnowledgePathRead,
    RelationshipPredicateRegistryRead,
    RelationshipCreate,
    RelationshipRead,
    RelationshipReviewCreate,
    RelationshipReviewEventRead,
    RelationshipUpdate,
)
from app.schemas.relationship_evidence import RelationshipEvidenceCreate, RelationshipEvidenceRead, RelationshipEvidenceUpdate
from app.schemas.graph_saved_view import GraphSavedViewCreate, GraphSavedViewRead
from app.security.dependencies import get_current_user, require_roles
from app.services import relationship_service

router = APIRouter(prefix="/relationships", tags=["relationships"])


@router.post("/views", response_model=GraphSavedViewRead, status_code=status.HTTP_201_CREATED)
def create_graph_view(
    payload: GraphSavedViewCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphSavedView:
    view = GraphSavedView(organization_id=current_user.organization_id, created_by=current_user.id,
                          name=payload.name, query=payload.query,
                          node_type=payload.node_type.value if payload.node_type else None)
    db.add(view)
    db.commit()
    db.refresh(view)
    return view


@router.get("/views", response_model=Page[GraphSavedViewRead])
def list_graph_views(
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10000),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[GraphSavedViewRead]:
    scope = (GraphSavedView.organization_id == current_user.organization_id,
             GraphSavedView.created_by == current_user.id)
    total = db.scalar(select(func.count(GraphSavedView.id)).where(*scope)) or 0
    rows = db.scalars(select(GraphSavedView).where(*scope)
                      .order_by(GraphSavedView.created_at.desc(), GraphSavedView.id.desc())
                      .limit(limit).offset(offset)).all()
    return Page(items=rows, total=total, limit=limit, offset=offset)


@router.get("/views/{view_id}/nodes", response_model=Page[KnowledgeNodeSearchRead])
def run_graph_view(
    view_id: UUID,
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10000),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[KnowledgeNodeSearchRead]:
    view = relationship_service.get_owned_graph_view(
        db, view_id=view_id, organization_id=current_user.organization_id, user_id=current_user.id,
    )
    items, total = relationship_service.search_knowledge_nodes(
        db, organization_id=current_user.organization_id, user_id=current_user.id, query=view.query,
        node_type=GraphNodeType(view.node_type) if view.node_type else None,
        limit=limit, offset=offset,
    )
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.delete("/views/{view_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_graph_view(
    view_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    view = relationship_service.get_owned_graph_view(
        db, view_id=view_id, organization_id=current_user.organization_id, user_id=current_user.id,
    )
    db.delete(view)
    db.commit()


@router.get("/predicates", response_model=RelationshipPredicateRegistryRead)
def list_relationship_predicates(
    current_user: User = Depends(get_current_user),
) -> RelationshipPredicateRegistryRead:
    """Return the versioned, read-only vocabulary for graph relationship writes."""
    return RelationshipPredicateRegistryRead(
        registry_version=REGISTRY_VERSION,
        items=list_relationship_predicate_payloads(),
    )


@router.get("/audit/summary", response_model=KnowledgeGraphAuditSummaryRead)
def get_graph_audit_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeGraphAuditSummaryRead:
    """Return current organization graph inventory counts; no quality rating is inferred."""
    return relationship_service.get_graph_audit_summary(
        db, organization_id=current_user.organization_id, user_id=current_user.id)


@router.get("/nodes/search", response_model=Page[KnowledgeNodeSearchRead])
def search_graph_nodes(
    q: str = Query(min_length=1, max_length=200),
    node_type: GraphNodeType | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10000),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[KnowledgeNodeSearchRead]:
    query = q.strip()
    if not query:
        raise HTTPException(status_code=422, detail="Search query must contain non-whitespace characters")
    items, total = relationship_service.search_knowledge_nodes(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        query=query,
        node_type=node_type,
        limit=limit,
        offset=offset,
    )
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/nodes/{node_type}/{node_id}/neighborhood", response_model=KnowledgeNeighborhoodRead)
def get_graph_neighborhood(
    node_type: GraphNodeType,
    node_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeNeighborhoodRead:
    """Load one bounded page of immediate typed neighbors; never loads a whole graph."""
    return relationship_service.get_knowledge_neighborhood(
        db, organization_id=current_user.organization_id, user_id=current_user.id,
        node_type=node_type, node_id=node_id, limit=limit, offset=offset,
    )


@router.get("/paths", response_model=list[KnowledgePathRead])
def find_relationship_paths(
    source_type: GraphNodeType,
    source_id: UUID,
    target_type: GraphNodeType,
    target_id: UUID,
    max_depth: int = Query(default=3, ge=1, le=5),
    max_paths: int = Query(default=5, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[KnowledgePathRead]:
    """Return bounded, tenant-scoped candidate paths; paths are not causal claims."""
    return relationship_service.find_knowledge_paths(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        source_type=source_type,
        source_id=source_id,
        target_type=target_type,
        target_id=target_id,
        max_depth=max_depth,
        max_paths=max_paths,
    )


@router.get("", response_model=Page[RelationshipRead])
def list_relationships(
    subject_id: UUID | None = Query(default=None),
    object_id: UUID | None = Query(default=None),
    source_claim_id: UUID | None = Query(default=None),
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[RelationshipRead]:
    items, total = relationship_service.list_relationships(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        subject_id=subject_id,
        object_id=object_id,
        source_claim_id=source_claim_id,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.post("", response_model=RelationshipRead, status_code=status.HTTP_201_CREATED)
def create_relationship(
    payload: RelationshipCreate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> Relationship:
    return relationship_service.create_relationship(
        db,
        organization_id=current_user.organization_id,
        subject_type=payload.subject_type,
        subject_id=payload.subject_id,
        predicate=payload.predicate,
        object_type=payload.object_type,
        object_id=payload.object_id,
        confidence=payload.confidence,
        source_id=payload.source_id,
        actor_user_id=current_user.id,
    )


@router.get("/{relationship_id}", response_model=RelationshipRead)
def get_relationship(
    relationship_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Relationship:
    return relationship_service.get_relationship_or_404(
        db, relationship_id=relationship_id, organization_id=current_user.organization_id,
        user_id=current_user.id,
    )


@router.get("/{relationship_id}/evidence", response_model=Page[RelationshipEvidenceRead])
def get_relationship_evidence_links(
    relationship_id: UUID,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[RelationshipEvidenceRead]:
    items, total = relationship_service.list_relationship_evidence(
        db, relationship_id=relationship_id, organization_id=current_user.organization_id,
        user_id=current_user.id,
        limit=pagination.limit, offset=pagination.offset,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.post("/{relationship_id}/evidence", response_model=RelationshipEvidenceRead, status_code=status.HTTP_201_CREATED)
def attach_relationship_evidence(
    relationship_id: UUID,
    payload: RelationshipEvidenceCreate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> RelationshipEvidenceRead:
    return relationship_service.attach_relationship_evidence(
        db, relationship_id=relationship_id, evidence_id=payload.evidence_id,
        organization_id=current_user.organization_id, relation=payload.relation,
        notes=payload.notes, actor_user_id=current_user.id,
    )


@router.patch("/{relationship_id}/evidence/{link_id}", response_model=RelationshipEvidenceRead)
def revise_relationship_evidence(
    relationship_id: UUID,
    link_id: UUID,
    payload: RelationshipEvidenceUpdate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> RelationshipEvidenceRead:
    return relationship_service.update_relationship_evidence(
        db, relationship_id=relationship_id, link_id=link_id,
        organization_id=current_user.organization_id, relation=payload.relation, notes=payload.notes,
        notes_provided="notes" in payload.model_fields_set, actor_user_id=current_user.id,
    )


@router.delete("/{relationship_id}/evidence/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
def detach_relationship_evidence(
    relationship_id: UUID,
    link_id: UUID,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> None:
    relationship_service.detach_relationship_evidence(
        db, relationship_id=relationship_id, link_id=link_id,
        organization_id=current_user.organization_id, actor_user_id=current_user.id,
    )


@router.get("/{relationship_id}/reviews", response_model=Page[RelationshipReviewEventRead])
def get_relationship_reviews(
    relationship_id: UUID,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[RelationshipReviewEventRead]:
    items, total = relationship_service.list_relationship_reviews(
        db,
        relationship_id=relationship_id,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.post(
    "/{relationship_id}/reviews",
    response_model=RelationshipReviewEventRead,
    status_code=status.HTTP_201_CREATED,
)
def create_relationship_review(
    relationship_id: UUID,
    payload: RelationshipReviewCreate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> RelationshipReviewEventRead:
    return relationship_service.create_relationship_review(
        db,
        relationship_id=relationship_id,
        organization_id=current_user.organization_id,
        to_status=payload.to_status,
        notes=payload.notes,
        actor_user_id=current_user.id,
    )


@router.patch("/{relationship_id}", response_model=RelationshipRead)
def update_relationship(
    relationship_id: UUID,
    payload: RelationshipUpdate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> Relationship:
    edge = relationship_service.get_relationship_or_404(
        db, relationship_id=relationship_id, organization_id=current_user.organization_id,
        user_id=current_user.id,
    )
    return relationship_service.update_relationship(
        db, relationship=edge, confidence=payload.confidence, status=payload.status, actor_user_id=current_user.id
    )
