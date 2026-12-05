"""
Source endpoints — tenant-scoped, writes require KNOWLEDGE_EDITOR_ROLES.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.enums import KNOWLEDGE_EDITOR_ROLES, UserRole
from app.models.audit_log import AuditLog
from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.evidence import Evidence
from app.models.source import Source
from app.models.user import User
from app.schemas.common import Page, PaginationParams, SortParams
from app.schemas.document import DocumentWithConversion
from app.schemas.source import SourceArchive, SourceCreate, SourceRead, SourceUpdate
from app.schemas.source_overview import (
    SourceDerivedStatus,
    SourceOverviewItem,
    SourceOverviewPage,
    SourceOverviewSort,
)
from app.security.dependencies import get_current_user, is_platform_admin, require_roles
from app.services import source_trash_files
from app.services import document_service, source_overview_service, source_service

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", response_model=Page[SourceRead])
def list_sources(
    source_type: str | None = Query(default=None),
    include_archived: bool = Query(default=False),
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[SourceRead]:
    items, total = source_service.list_sources(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        source_type=source_type,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
        include_archived=include_archived,
    )
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)


# Registered before /{source_id}, which would otherwise match "overview".
@router.get("/overview", response_model=SourceOverviewPage)
def sources_overview(
    source_id: UUID | None = Query(default=None, alias="id"),
    search: str | None = Query(default=None, max_length=500),
    source_type: str | None = Query(default=None, max_length=100),
    status_filter: SourceDerivedStatus | None = Query(default=None, alias="status"),
    sort: SourceOverviewSort = Query(default=SourceOverviewSort.UPDATED),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    # Archived sources are hidden unless asked for (V5-source-archive-state); ?id= returns one either way.
    include_archived: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SourceOverviewPage:
    """The Sources list's rows: each source with its derived status, counts
    and last activity, filtered, ordered and paged server-side. With ?id= it
    is the Source detail header's one row, whatever filters the list had, and
    an unknown id is a 404."""
    if source_id:
        source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                         user_id=current_user.id)
        search = source_type = status_filter = None
        offset = 0
    rows, total, counts_by_status = source_overview_service.get_overview(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        limit=limit,
        offset=offset,
        source_id=source_id,
        search=search,
        source_type=source_type,
        status=status_filter,
        sort=sort,
        include_archived=include_archived,
    )
    items = [
        SourceOverviewItem(
            **SourceRead.model_validate(r["source"]).model_dump(),
            counts=r["counts"],
            derived_status=r["derived_status"],
            last_activity_at=r["last_activity_at"],
            file_size=r["file_size"],
            mime_type=r["mime_type"],
        )
        for r in rows
    ]
    return SourceOverviewPage(
        items=items, total=total, limit=limit, offset=offset, counts_by_status=counts_by_status
    )


# The export holds every matching row; past this the list should be filtered first (V5-source-export).
EXPORT_MAX_ROWS = 10000
EXPORT_COLUMNS = ["id", "title", "source_type", "status", "documents", "knowledge_objects", "claims", "evidence",
                  "author", "publisher", "publication_date", "url", "doi", "last_activity_at"]


def _csv_cell(value) -> str:
    """A spreadsheet must not run a title as a formula (CSV injection): a cell starting with = + - @ or a control
    character is prefixed with an apostrophe."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.get("/export.csv")
def export_sources(
    search: str | None = Query(default=None, max_length=500),
    source_type: str | None = Query(default=None, max_length=100),
    status_filter: SourceDerivedStatus | None = Query(default=None, alias="status"),
    sort: SourceOverviewSort = Query(default=SourceOverviewSort.UPDATED),
    include_archived: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """The Sources list as CSV (V5-source-export): the same filters and order as /sources/overview, every matching
    row in one response (up to EXPORT_MAX_ROWS), UTF-8 with a BOM so spreadsheet programs read Persian titles."""
    import csv
    import io

    rows, total, _ = source_overview_service.get_overview(
        db, organization_id=current_user.organization_id, user_id=current_user.id, limit=EXPORT_MAX_ROWS, offset=0,
        search=search, source_type=source_type, status=status_filter, sort=sort, include_archived=include_archived,
    )
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(EXPORT_COLUMNS)
    for r in rows:
        s, c = r["source"], r["counts"]
        writer.writerow([_csv_cell(v) for v in (
            s.id, s.title, s.source_type, SourceDerivedStatus(r["derived_status"]).value, c["documents"], c["knowledge_objects"], c["claims"],
            c["evidence"], s.author, s.publisher, s.publication_date, s.url, s.doi, r["last_activity_at"].isoformat())])
    headers = {"Content-Disposition": 'attachment; filename="sources.csv"', "X-Total-Count": str(total)}
    return Response(content="\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)


@router.post("", response_model=SourceRead, status_code=201)
def create_source(
    payload: SourceCreate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> Source:
    return source_service.create_source(
        db,
        organization_id=current_user.organization_id,
        source_type=payload.source_type,
        title=payload.title,
        author=payload.author,
        url=payload.url,
        doi=payload.doi,
        pmid=payload.pmid,
        isbn=payload.isbn,
        publisher=payload.publisher,
        publication_date=payload.publication_date,
        access_status=payload.access_status,
        rights_status=payload.rights_status,
        reliability_score=payload.reliability_score,
        metadata=payload.metadata,
        actor_user_id=current_user.id,
    )


@router.get("/{source_id}", response_model=SourceRead)
def get_source(
    source_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Source:
    return source_service.get_source_or_404(
        db, source_id=source_id, organization_id=current_user.organization_id, user_id=current_user.id
    )


@router.get("/{source_id}/history")
def source_history(source_id: UUID, pagination: PaginationParams = Depends(),
                   current_user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """Recorded source actions, not a reconstruction of past source contents."""
    source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                    user_id=current_user.id)
    stmt = select(AuditLog).where(AuditLog.organization_id == current_user.organization_id,
                                  AuditLog.resource_type == "source", AuditLog.resource_id == source_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    records = db.scalars(stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                         .limit(pagination.limit).offset(pagination.offset)).all()
    return {"total": total, "limit": pagination.limit, "offset": pagination.offset,
            "items": [{"id": row.id, "action": row.action, "at": row.created_at}
                      for row in records]}


@router.get("/{source_id}/provenance")
def source_provenance(source_id: UUID, pagination: PaginationParams = Depends(),
                      current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Evidence locations for one owned source, with bounded claim-link counts."""
    source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                    user_id=current_user.id)
    scope = Evidence.organization_id == current_user.organization_id, Evidence.source_id == source_id
    total = db.scalar(select(func.count()).select_from(Evidence).where(*scope)) or 0
    rows = db.execute(select(Evidence, Document.title).outerjoin(
        Document, (Document.id == Evidence.document_id) &
                  (Document.organization_id == Evidence.organization_id) &
                  (Document.source_id == Evidence.source_id))
        .where(*scope).order_by(Evidence.created_at.desc(), Evidence.id.desc())
        .limit(pagination.limit).offset(pagination.offset)).all()
    ids = [evidence.id for evidence, _ in rows]
    counts = dict(db.execute(select(ClaimEvidence.evidence_id, func.count()).where(
        ClaimEvidence.organization_id == current_user.organization_id,
        ClaimEvidence.evidence_id.in_(ids)).group_by(ClaimEvidence.evidence_id)).all()) if ids else {}
    return {"total": total, "limit": pagination.limit, "offset": pagination.offset,
            "items": [{"id": e.id, "summary": e.summary, "status": e.status.value,
                       "strength": e.evidence_strength.value, "source_generated": e.source_generated,
                       "human_reviewed": e.human_reviewed, "document_title": title,
                       "document_id": e.document_id, "document_chunk_id": e.document_chunk_id,
                       "document_element_id": e.document_element_id, "page_number": e.page_number,
                       "location": e.location, "claim_links_count": counts.get(e.id, 0)}
                      for e, title in rows]}


@router.get("/{source_id}/provenance/{evidence_id}/claims")
def source_provenance_claims(source_id: UUID, evidence_id: UUID, pagination: PaginationParams = Depends(),
                             current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Claim links for one evidence row, fetched only when the reader expands it."""
    source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                    user_id=current_user.id)
    evidence = db.scalar(select(Evidence.id).where(Evidence.id == evidence_id,
                                                  Evidence.source_id == source_id,
                                                  Evidence.organization_id == current_user.organization_id))
    if evidence is None:
        raise HTTPException(404, "Evidence not found")
    scope = (ClaimEvidence.organization_id == current_user.organization_id,
             ClaimEvidence.evidence_id == evidence_id, Claim.organization_id == current_user.organization_id)
    total = db.scalar(select(func.count()).select_from(ClaimEvidence).join(
        Claim, Claim.id == ClaimEvidence.claim_id).where(*scope)) or 0
    rows = db.execute(select(ClaimEvidence, Claim).join(Claim, Claim.id == ClaimEvidence.claim_id)
                      .where(*scope).order_by(ClaimEvidence.created_at, ClaimEvidence.id)
                      .limit(pagination.limit).offset(pagination.offset)).all()
    return {"total": total, "limit": pagination.limit, "offset": pagination.offset,
            "items": [{"claim_id": claim.id, "knowledge_object_id": claim.knowledge_object_id,
                       "predicate": claim.predicate, "object_value": claim.object_value,
                       "object_entity_id": claim.object_entity_id, "claim_status": claim.status.value,
                       "relation": link.relation.value, "weight": str(link.weight) if link.weight is not None else None}
                      for link, claim in rows]}


@router.patch("/{source_id}", response_model=SourceRead)
def update_source(
    source_id: UUID,
    payload: SourceUpdate,
    current_user: User = Depends(require_roles(*KNOWLEDGE_EDITOR_ROLES)),
    db: Session = Depends(get_db),
) -> Source:
    source = source_service.get_source_or_404(
        db, source_id=source_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    return source_service.update_source(
        db,
        source=source,
        actor_user_id=current_user.id,
        **payload.model_dump(exclude_unset=True),
    )


@router.post("/{source_id}/archive", response_model=SourceRead)
def archive_source(
    source_id: UUID,
    payload: SourceArchive | None = None,
    current_user: User = Depends(require_roles(UserRole.OWNER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> Source:
    """Archive a source (owner or admin): it leaves the lists; nothing is deleted. Audit-logged."""
    source = source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                             user_id=current_user.id)
    return source_service.set_archived(db, source=source, actor_user_id=current_user.id, archived=True,
                                       reason=payload.reason if payload else None)


@router.post("/{source_id}/unarchive", response_model=SourceRead)
def unarchive_source(
    source_id: UUID,
    current_user: User = Depends(require_roles(UserRole.OWNER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> Source:
    """Bring an archived source back into the lists (owner or admin). Audit-logged."""
    source = source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                             user_id=current_user.id)
    if source.archive_reason == "private_trash":
        raise HTTPException(409, "Restore this source from trash")
    return source_service.set_archived(db, source=source, actor_user_id=current_user.id, archived=False)


def _trash_source(db, user, source_id):
    query = select(Source).where(Source.id == source_id)
    if not is_platform_admin(db, user.id):
        query = query.where(Source.organization_id == user.organization_id, Source.owner_user_id == user.id)
    source = db.scalar(query.with_for_update())
    if source is None:
        raise HTTPException(404, "Source not found")
    return source


@router.delete("/{source_id}", status_code=204)
def trash_source(source_id: UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    source = _trash_source(db, current_user, source_id)
    if source.archive_reason != "private_trash":
        source_trash_files.relocate(db, source)
        source_service.set_archived(db, source=source, actor_user_id=current_user.id,
                                    archived=True, reason="private_trash")
    return Response(status_code=204)


@router.get("/trash/items")
def trash_items(owner_id: UUID | None = None, current_user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    owner = owner_id or current_user.id
    query = select(Source).where(Source.owner_user_id == owner, Source.archive_reason == "private_trash",
                                 Source.archived_at.is_not(None))
    if not is_platform_admin(db, current_user.id):
        query = query.where(Source.owner_user_id == current_user.id, Source.organization_id == current_user.organization_id)
    return [{"id": s.id, "title": s.title, "deleted_at": s.archived_at}
            for s in db.scalars(query.order_by(Source.archived_at.desc()))]


@router.post("/{source_id}/trash/restore", status_code=204)
@router.delete("/{source_id}/trash/purge", status_code=204)
def resolve_trash(source_id: UUID, request: Request, current_user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    source = _trash_source(db, current_user, source_id)
    if source.archived_at is None or source.archive_reason != "private_trash":
        raise HTTPException(409, "Source is not in the trash")
    if request.method == "DELETE":
        cleanup = source_trash_files.purge_paths(db, source)
        source_service.delete_source(db, source=source, actor_user_id=current_user.id)
    else:
        cleanup = source_trash_files.relocate(db, source, restoring=True)
        source_service.set_archived(db, source=source, actor_user_id=current_user.id, archived=False)
    for path in cleanup:
        path.unlink(missing_ok=True)
    return Response(status_code=204)


@router.get("/{source_id}/documents", response_model=Page[DocumentWithConversion])
def list_documents_for_source(
    source_id: UUID,
    pagination: PaginationParams = Depends(),
    sort: SortParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Page[DocumentWithConversion]:
    """The Source detail's documents, each with its current conversion, so the
    list needs no call per document."""
    source_service.get_source_or_404(
        db, source_id=source_id, organization_id=current_user.organization_id, user_id=current_user.id
    )
    rows, total = document_service.list_documents_with_conversion(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        source_id=source_id,
        sort=sort,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    items = [
        DocumentWithConversion(
            **DocumentWithConversion.model_validate(r["document"]).model_dump(exclude={"current_conversion"}),
            current_conversion=r["current_conversion"],
        )
        for r in rows
    ]
    return Page(items=items, total=total, limit=pagination.limit, offset=pagination.offset)

