"""
Knowledge Object endpoints (master spec section 50 `/knowledge` group).

GET  /knowledge/search        -- alias of GET /knowledge with ?search=
GET  /knowledge/overview      -- the Knowledge list's rows with per-object counts
GET  /knowledge/{id}
POST /knowledge
PATCH /knowledge/{id}
POST /knowledge/{id}/publish
DELETE /knowledge/{id}         -- archives, does not hard-delete
GET  /knowledge/{id}/entities
GET  /knowledge/{id}/claims
GET  /knowledge/{id}/provenance -- claims with their evidence, sources and documents
GET  /knowledge/{id}/relations
GET  /knowledge/{id}/versions
GET  /knowledge/{id}/gaps
"""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, EmailStr
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.source import Source
from app.services.audit import record_audit_log

from app.db.session import get_db
from app.models.enums import GraphNodeType, KNOWLEDGE_EDITOR_ROLES, KnowledgeObjectStatus
from app.models.knowledge_object import KnowledgeObject
from app.models.user import User
from app.schemas.claim import ClaimRead
from app.schemas.common import Page, PaginationParams, SortParams
from app.schemas.entity import EntityRead
from app.schemas.knowledge_gap import KnowledgeGapRead
from app.schemas.knowledge_object import (
    KnowledgeObjectCreate,
    KnowledgeObjectRead,
    KnowledgeObjectUpdate,
)
from app.schemas.knowledge_overview import KnowledgeOverviewItem, KnowledgeOverviewPage, KnowledgeOverviewSort
from app.schemas.knowledge_version import KnowledgeVersionRead
from app.schemas.knowledge_graph_version import KnowledgeGraphVersionRead, GraphVersionCompareRead
from app.schemas.provenance import ProvenanceRead
from app.schemas.relationship import RelationshipRead
from app.security.dependencies import get_current_user, require_roles
from app.services import entity_service, knowledge_gap_service, knowledge_service, knowledge_representation
from app.services import claim_service, knowledge_overview_service, provenance_service
from app.services import knowledge_graph_version_service
from app.services import knowledge_sharing_service
from app.services import knowledge_refresh_service
from app.services.relationship_service import list_relationships_for_node

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


class KnowledgeShareIn(BaseModel):
    recipient_email: EmailStr

    model_config = {"extra": "forbid"}


@router.get("/shared-with-me")
def list_shared_knowledge(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """List knowledge objects explicitly shared for answers in this user's chat."""
    return knowledge_sharing_service.list_shared_with_user(
        db, organization_id=current_user.organization_id, recipient_user_id=current_user.id,
    )


@router.get("/{object_id}/shares")
def list_knowledge_shares(
    object_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    return knowledge_sharing_service.list_owned_shares(
        db, organization_id=current_user.organization_id, user_id=current_user.id,
        knowledge_object_id=object_id,
    )


@router.post("/{object_id}/shares", status_code=status.HTTP_201_CREATED)
def grant_knowledge_share(
    object_id: UUID,
    payload: KnowledgeShareIn,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> dict:
    return knowledge_sharing_service.grant_knowledge_share(
        db, organization_id=current_user.organization_id, owner_user_id=current_user.id,
        knowledge_object_id=object_id, recipient_email=str(payload.recipient_email),
    )


@router.delete("/{object_id}/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_knowledge_share(
    object_id: UUID,
    share_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    knowledge_sharing_service.revoke_knowledge_share(
        db, organization_id=current_user.organization_id, owner_user_id=current_user.id,
        knowledge_object_id=object_id, share_id=share_id,
    )


@router.get("", response_model=Page[KnowledgeObjectRead])
def list_knowledge_objects(
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    search: str | None = Query(default=None, max_length=500),
    object_type: str | None = Query(default=None, max_length=100),
    status_filter: KnowledgeObjectStatus | None = Query(default=None, alias="status"),
    # Objects with claims backed by this source's evidence (Source detail, V5-source-detail-tab-knowledge).
    source_id: UUID | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[KnowledgeObjectRead]:
    items, total = knowledge_service.list_knowledge_objects(
        db,
        organization_id=current_user.organization_id, user_id=current_user.id,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
        search=search,
        object_type=object_type,
        status=status_filter,
        source_id=source_id,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.get("/{knowledge_object_id}/evidence-by-kind")
def evidence_by_kind(
    knowledge_object_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """The object's evidence counted per kind (V5-knowledge-detail-evidence-kind): each evidence row linked to one of
    its claims counts once, in its own kind; `unclassified` counts rows with no kind yet. One grouped query; counts
    only, no rating (ADR-024)."""
    from sqlalchemy import distinct, func, select

    from app.models.claim import Claim
    from app.models.claim_evidence import ClaimEvidence
    from app.models.enums import EvidenceKind
    from app.models.evidence import Evidence
    from app.models.source import Source

    org = current_user.organization_id
    knowledge_service.get_knowledge_object_or_404(db, object_id=knowledge_object_id, organization_id=org, user_id=current_user.id)
    rows = db.execute(
        select(Evidence.kind, func.count(distinct(Evidence.id)))
        .join(ClaimEvidence, ClaimEvidence.evidence_id == Evidence.id)
        .join(Claim, Claim.id == ClaimEvidence.claim_id)
        .join(Source, Source.id == Evidence.source_id)
        .where(
            Claim.knowledge_object_id == knowledge_object_id,
            Claim.organization_id == org,
            Evidence.organization_id == org,
            Source.organization_id == org,
            Source.owner_user_id == current_user.id,
        )
        .group_by(Evidence.kind)
    ).all()
    found = {(k.value if k else "unclassified"): n for k, n in rows}
    by_kind = {k.value: found.get(k.value, 0) for k in EvidenceKind}
    by_kind["unclassified"] = found.get("unclassified", 0)
    return {"knowledge_object_id": str(knowledge_object_id), "total": sum(by_kind.values()), "by_kind": by_kind}


@router.get("/search", response_model=Page[KnowledgeObjectRead])
def search_knowledge_objects(
    q: str = Query(min_length=1, max_length=500),
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[KnowledgeObjectRead]:
    """Section 50 lists `GET /knowledge/search` as its own path. Phase 2
    implements it as simple ILIKE text search; semantic (pgvector) search
    arrives once document_chunks/embeddings exist in Phase 3."""
    # No `sort` here, deliberately: search results are relevance-ordered
    # and an arbitrary sort would discard the ranking that is the point of
    # a search endpoint. See tests/test_sorting.py::_EXCLUDED.
    items, total = knowledge_service.list_knowledge_objects(
        db,
        organization_id=current_user.organization_id, user_id=current_user.id,
        limit=pagination.limit,
        offset=pagination.offset,
        search=q,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


# Registered before /{object_id}, which would otherwise match "overview".
@router.get("/overview", response_model=KnowledgeOverviewPage)
def knowledge_overview(
    search: str | None = Query(default=None, max_length=500),
    object_type: str | None = Query(default=None, max_length=100),
    status_filter: KnowledgeObjectStatus | None = Query(default=None, alias="status"),
    sort: KnowledgeOverviewSort = Query(default=KnowledgeOverviewSort.ACTION_NEEDED),
    include_finished: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    knowledge_object_id: UUID | None = Query(default=None, alias="id"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeOverviewPage:
    """The Knowledge list's rows: the same filters as GET /knowledge, plus the
    per-object counts, ordered and paged server-side. Archived objects are
    left out; finished ones only with include_finished=true.

    With ?id= it is the Knowledge detail header's one row
    (any status), whatever filters the list had; an unknown id is a 404."""
    if knowledge_object_id:
        knowledge_service.get_knowledge_object_or_404(
            db, object_id=knowledge_object_id, organization_id=current_user.organization_id, user_id=current_user.id
        )
        search = object_type = status_filter = None
        offset = 0
    rows, total = knowledge_overview_service.get_overview(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        limit=limit,
        offset=offset,
        search=search,
        object_type=object_type,
        status=status_filter,
        sort=sort,
        include_finished=include_finished,
        object_id=knowledge_object_id,
    )
    items = [
        KnowledgeOverviewItem(
            **KnowledgeObjectRead.model_validate(r["object"]).model_dump(), counts=r["counts"], finished=r["finished"]
        )
        for r in rows
    ]
    return KnowledgeOverviewPage(items=items, total=total, limit=limit, offset=offset, finished_visible=include_finished)


@router.post("", response_model=KnowledgeObjectRead, status_code=status.HTTP_201_CREATED)
def create_knowledge_object(
    payload: KnowledgeObjectCreate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> KnowledgeObject:
    try:
        return knowledge_service.create_knowledge_object(
            db,
            organization_id=current_user.organization_id,
            canonical_name=payload.canonical_name,
            slug=payload.slug,
            object_type=payload.object_type,
            description=payload.description,
            language=payload.language,
            confidence=payload.confidence,
            actor_user_id=current_user.id,
        )
    except knowledge_service.SlugConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="A knowledge object with this slug already exists"
        ) from None


@router.get("/{object_id}", response_model=KnowledgeObjectRead)
def get_knowledge_object(
    object_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> KnowledgeObject:
    return knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )


@router.patch("/{object_id}", response_model=KnowledgeObjectRead)
def update_knowledge_object(
    object_id: UUID,
    payload: KnowledgeObjectUpdate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> KnowledgeObject:
    obj = knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    return knowledge_service.update_knowledge_object(
        db,
        obj=obj,
        canonical_name=payload.canonical_name,
        description=payload.description,
        status=payload.status,
        language=payload.language,
        confidence=payload.confidence,
        public_visibility=payload.public_visibility,
        ai_visibility=payload.ai_visibility,
        change_summary=payload.change_summary,
        actor_user_id=current_user.id,
        category_id=payload.category_id,
    )


@router.post("/{object_id}/publish", response_model=KnowledgeObjectRead)
def publish_knowledge_object(
    object_id: UUID,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> KnowledgeObject:
    obj = knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    return knowledge_service.publish_knowledge_object(db, obj=obj, actor_user_id=current_user.id)


@router.delete("/{object_id}", response_model=KnowledgeObjectRead)
def archive_knowledge_object(
    object_id: UUID,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> KnowledgeObject:
    obj = knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    return knowledge_service.archive_knowledge_object(db, obj=obj, actor_user_id=current_user.id)


@router.get("/{object_id}/entities", response_model=Page[EntityRead])
def list_entities_for_knowledge_object(
    object_id: UUID,
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[EntityRead]:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    items, total = entity_service.list_entities(
        db,
        organization_id=current_user.organization_id, user_id=current_user.id,
        knowledge_object_id=object_id,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.get("/{object_id}/claims", response_model=Page[ClaimRead])
def list_claims_for_knowledge_object(
    object_id: UUID,
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[ClaimRead]:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    items, total = claim_service.list_claims(
        db,
        organization_id=current_user.organization_id, user_id=current_user.id,
        knowledge_object_id=object_id,
        status=None,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.get("/{object_id}/provenance", response_model=ProvenanceRead)
def get_provenance_for_knowledge_object(
    object_id: UUID,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """One page of the object's claims, each with its evidence links, plus
    the evidence, sources and documents those links reach, keyed by id."""
    return provenance_service.get_knowledge_provenance(
        db,
        ko_id=object_id,
        org_id=current_user.organization_id, user_id=current_user.id,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/{object_id}/relations", response_model=Page[RelationshipRead])
def list_relations_for_knowledge_object(
    object_id: UUID,
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[RelationshipRead]:
    """Relationships where this Knowledge Object is either endpoint."""
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    items, total = list_relationships_for_node(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        node_id=object_id,
        node_type=GraphNodeType.KNOWLEDGE_OBJECT,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


@router.get("/{object_id}/versions", response_model=list[KnowledgeVersionRead])
def list_versions_for_knowledge_object(
    object_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    return knowledge_service.list_knowledge_versions(
        db, knowledge_object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )


@router.get("/{object_id}/graph-versions", response_model=Page[KnowledgeGraphVersionRead])
def list_graph_versions_for_knowledge_object(
    object_id: UUID,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[KnowledgeGraphVersionRead]:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id,
    )
    total, rows = knowledge_graph_version_service.list_versions(
        db, organization_id=current_user.organization_id, knowledge_object_id=object_id,
        limit=pagination.limit, offset=pagination.offset,
    )
    return Page(items=rows, total=total, limit=pagination.limit, offset=pagination.offset)


@router.get("/{object_id}/graph-versions/compare", response_model=GraphVersionCompareRead)
def compare_graph_versions_for_knowledge_object(
    object_id: UUID,
    from_version: int = Query(ge=0),
    to_version: int = Query(ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphVersionCompareRead:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id,
    )
    return knowledge_graph_version_service.compare_versions(
        db, organization_id=current_user.organization_id, knowledge_object_id=object_id,
        from_version=from_version, to_version=to_version,
    )


@router.get("/{object_id}/gaps", response_model=Page[KnowledgeGapRead])
def list_gaps_for_knowledge_object(
    object_id: UUID,
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[KnowledgeGapRead]:
    knowledge_service.get_knowledge_object_or_404(
        db, object_id=object_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    items, total = knowledge_gap_service.list_knowledge_gaps(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        knowledge_object_id=object_id,
        status=None,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


# --- Machine-readable representations (§11, §12, §25) -----------------------
#
# All three formats are generated from the SAME canonical Knowledge Object,
# so they cannot drift. Before this existed, the only Markdown in the system
# was the WordPress plugin rendering `post_content` - WordPress's copy, not
# the canonical object. See ADR-067.


@router.get("/{knowledge_object_id}/markdown", response_class=PlainTextResponse)
def knowledge_markdown(
    knowledge_object_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlainTextResponse:
    """Canonical Markdown. Every claim carries its status and evidence
    strength, so a draft claim cannot be mistaken for an established one."""
    markdown = knowledge_representation.to_markdown(
        db, knowledge_object_id=knowledge_object_id,
        organization_id=current_user.organization_id,
    )
    if markdown is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Knowledge object not found")
    return PlainTextResponse(content=markdown, media_type="text/markdown; charset=utf-8")


@router.get("/{knowledge_object_id}/representation")
def knowledge_json_representation(
    knowledge_object_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Structured JSON with an explicit `coverage` block."""
    data = knowledge_representation.to_json(
        db, knowledge_object_id=knowledge_object_id,
        organization_id=current_user.organization_id,
    )
    if data is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Knowledge object not found")
    return data


@router.get("/{knowledge_object_id}/jsonld")
def knowledge_json_ld(
    knowledge_object_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """schema.org JSON-LD.

    ONLY approved, evidence-backed claims appear. A draft claim published as
    structured data is a public assertion the merchant cannot support."""
    document = knowledge_representation.to_json_ld(
        db, knowledge_object_id=knowledge_object_id,
        organization_id=current_user.organization_id,
    )
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Knowledge object not found")
    return document


@router.get("/{object_id}/source-list")
def knowledge_source_list(object_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    knowledge_service.get_knowledge_object_or_404(db, object_id=object_id, organization_id=user.organization_id,
                                                 user_id=user.id)
    return db.execute(text("""
        SELECT s.id, s.title, l.added_at FROM knowledge_source_list l JOIN sources s ON s.id=l.source_id
        WHERE l.knowledge_id=:topic AND s.organization_id=:org AND s.owner_user_id=:owner
        ORDER BY l.added_at, s.id
    """), {"topic": object_id, "org": user.organization_id, "owner": user.id}).mappings().all()


@router.api_route("/{object_id}/source-list/{source_id}", methods=["PUT", "DELETE"])
def change_knowledge_source(request: Request, object_id: UUID, source_id: UUID,
                            user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)), db: Session = Depends(get_db)):
    obj = knowledge_service.get_knowledge_object_or_404(db, object_id=object_id, organization_id=user.organization_id,
                                                       user_id=user.id)
    source = db.scalar(select(Source).where(Source.id == source_id, Source.organization_id == user.organization_id,
                                             Source.owner_user_id == user.id))
    if source is None or obj.owner_user_id != user.id:
        raise HTTPException(404, "Not found")
    adding = request.method == "PUT"
    statement = ("INSERT INTO knowledge_source_list (knowledge_id,source_id) VALUES (:topic,:source) "
                 "ON CONFLICT DO NOTHING RETURNING source_id" if adding else
                 "DELETE FROM knowledge_source_list WHERE knowledge_id=:topic AND source_id=:source RETURNING source_id")
    changed = db.scalar(text(statement), {"topic": object_id, "source": source_id}) is not None
    if changed:
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id, resource_type="knowledge_object",
                         resource_id=object_id, action="source_list.add" if adding else "source_list.remove",
                         new_value={"source_id": str(source_id), "title": source.title})
    db.commit()
    return {"changed": changed}


class RefreshKnowledgeIn(BaseModel):
    policy_id: UUID

    model_config = {"extra": "forbid"}


@router.get("/{object_id}/refreshes")
def knowledge_refreshes(object_id: UUID, limit: int = Query(default=20, ge=1, le=50),
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Owner-private run history. The generated draft is in the immutable knowledge version snapshot."""
    from app.models.knowledge_refresh import KnowledgeRefresh

    knowledge_service.get_knowledge_object_or_404(db, object_id=object_id,
        organization_id=user.organization_id, user_id=user.id)
    rows = db.execute(select(KnowledgeRefresh).where(KnowledgeRefresh.knowledge_object_id == object_id,
        KnowledgeRefresh.organization_id == user.organization_id,
        KnowledgeRefresh.owner_user_id == user.id).order_by(KnowledgeRefresh.created_at.desc()).limit(limit)).scalars()
    return [knowledge_refresh_service.out(db, row) for row in rows]


@router.post("/{object_id}/refresh", status_code=202)
def refresh_knowledge(object_id: UUID, body: RefreshKnowledgeIn,
                      user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
                      db: Session = Depends(get_db)):
    row = knowledge_refresh_service.start(db, object_id=object_id, org=user.organization_id,
                                          owner=user.id, policy_id=body.policy_id)
    return knowledge_refresh_service.out(db, row)


@router.get("/{object_id}/refreshes/{refresh_id}")
def get_knowledge_refresh(object_id: UUID, refresh_id: UUID,
                          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = knowledge_refresh_service._owned(db, refresh_id=refresh_id, object_id=object_id,
                                            org=user.organization_id, owner=user.id)
    return knowledge_refresh_service.out(db, row)


@router.post("/{object_id}/refreshes/{refresh_id}/advance", status_code=202)
def advance_knowledge_refresh(object_id: UUID, refresh_id: UUID, background: BackgroundTasks,
                              user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
                              db: Session = Depends(get_db)):
    """Reentrant checkpoint: schedule extraction, await coverage, then save one draft version."""
    from app.api.v1.ai_center import _run_in_background
    from app.api.v1.synthesis import dispatch
    from app.models.synthesis import SynthesisRun

    row, jobs, run_id = knowledge_refresh_service.advance(db, refresh_id=refresh_id,
        object_id=object_id, org=user.organization_id, owner=user.id)
    for job_id in jobs:
        background.add_task(_run_in_background, job_id)
    if run_id:
        run = db.scalar(select(SynthesisRun).where(SynthesisRun.id == run_id,
                                                   SynthesisRun.organization_id == user.organization_id))
        if run:
            background.add_task(dispatch, run)
    return knowledge_refresh_service.out(db, row)

