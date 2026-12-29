"""
Source endpoints — tenant-scoped, writes require KNOWLEDGE_EDITOR_ROLES.
"""

import csv
import io
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.enums import KNOWLEDGE_EDITOR_ROLES, UserRole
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
    SourceProcessingReportItem,
    SourceProcessingReportPage,
    SourceProcessingReportStatus,
)
from app.security.dependencies import get_current_user, require_roles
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
            report_status=r["report_status"],
            last_activity_at=r["last_activity_at"],
            file_size=r["file_size"],
            mime_type=r["mime_type"],
        )
        for r in rows
    ]
    return SourceOverviewPage(
        items=items, total=total, limit=limit, offset=offset, counts_by_status=counts_by_status
    )


# Registered before /{source_id}, which would otherwise match "processing-report".
@router.get("/processing-report", response_model=SourceProcessingReportPage)
def sources_processing_report(
    source_id: UUID | None = Query(default=None, alias="id"),
    report_status: SourceProcessingReportStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SourceProcessingReportPage:
    """Mandatory source-processing report (master prompt section 20.7): every
    source with its processing status, publication-integrity status and report
    status, exclusion reason, verification source and verification timestamp.
    Retracted articles are listed as NOT_USED_RETRACTED."""
    if source_id:
        source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                         user_id=current_user.id)
        offset = 0
        report_status = None
    rows, total, counts = source_overview_service.get_processing_report(
        db,
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        limit=limit,
        offset=offset,
        source_id=source_id,
        report_status=report_status,
    )
    return SourceProcessingReportPage(
        items=[_report_item(row) for row in rows], total=total, limit=limit, offset=offset,
        counts_by_report_status=counts,
    )


def _report_item(row: dict) -> SourceProcessingReportItem:
    source: Source = row["source"]
    metadata = source.metadata_ or {}
    journal = next((value.strip() for value in (metadata.get("journal"), metadata.get("container_title"))
                    if isinstance(value, str) and value.strip()), None)
    year = str(metadata.get("year", ""))
    publication_year = int(year) if len(year) == 4 and year.isascii() and year.isdecimal() and year != "0000" else None
    return SourceProcessingReportItem(
        source_id=source.id, title=source.title, source_type=source.source_type,
        author=source.author, journal=journal, publisher=source.publisher,
        publication_year=source.publication_date.year if source.publication_date else publication_year,
        doi=source.doi, pmid=source.pmid, isbn=source.isbn, registration_method=source.registration_method,
        processing_status=row["derived_status"], report_status=row["report_status"],
        exclusion_reason=row["exclusion_reason"], publication_integrity_status=row["publication_integrity_status"],
        scientific_evidence_eligible=row["scientific_evidence_eligible"],
        verification_source=row["verification_source"], verification_sources=row["verification_sources"],
        verification_timestamp=row["verification_timestamp"], retraction_date=row["retraction_date"],
        retraction_reason=row["retraction_reason"], retraction_notice_url=row["retraction_notice_url"],
        restricted_contextual_use=row["restricted_contextual_use"],
        restricted_methodological_use=row["restricted_methodological_use"],
        evidence=row["counts"]["evidence"], last_activity_at=row["last_activity_at"],
    )


# The export holds every matching row; past this the list should be filtered first (V5-source-export).
EXPORT_MAX_ROWS = 10000
EXPORT_COLUMNS = ["id", "title", "source_type", "status", "documents", "knowledge_objects", "claims", "evidence",
                  "author", "publisher", "publication_date", "url", "doi", "last_activity_at"]


def _csv_cell(value) -> str:
    """A spreadsheet must not run a title as a formula (CSV injection): a cell starting with = + - @ or a control
    character is prefixed with an apostrophe."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("\t", "\r", "\n") or text.lstrip()[:1] in ("=", "+", "-", "@") else text


@router.get("/processing-report.csv")
def export_processing_report(
    report_status: SourceProcessingReportStatus | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export the same tenant-scoped publication integrity record as the report."""
    rows, total, _ = source_overview_service.get_processing_report(
        db, organization_id=current_user.organization_id, user_id=current_user.id,
        limit=EXPORT_MAX_ROWS, offset=0, report_status=report_status,
    )
    if total > EXPORT_MAX_ROWS:
        raise HTTPException(413, "The report exceeds the CSV row limit. Filter by report status or use report pages.")
    columns = list(SourceProcessingReportItem.model_fields)
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        item = _report_item(row).model_dump(mode="json")
        item["verification_sources"] = ", ".join(item["verification_sources"])
        writer.writerow({name: _csv_cell(value) for name, value in item.items()})
    return Response(content="\ufeff" + stream.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="source-processing-report.csv"', "X-Total-Count": str(total),
    })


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
def get_source_history(
    source_id: UUID,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Paginated, owner-scoped history of source changes and its document ingestion events."""
    from sqlalchemy import and_, func, or_, select
    from app.models.audit_log import AuditLog
    from app.models.document import Document

    source = source_service.get_source_or_404(
        db, source_id=source_id, organization_id=current_user.organization_id, user_id=current_user.id,
    )
    document_ids = select(Document.id).where(
        Document.organization_id == current_user.organization_id,
        Document.source_id == source.id,
    )
    event_filter = or_(
        and_(AuditLog.resource_type == "source", AuditLog.resource_id == source.id),
        and_(AuditLog.resource_type == "document", AuditLog.resource_id.in_(document_ids)),
    )
    stmt = (select(AuditLog, User)
            .outerjoin(User, and_(User.id == AuditLog.user_id,
                                  User.organization_id == AuditLog.organization_id))
            .where(AuditLog.organization_id == current_user.organization_id, event_filter))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                      .limit(pagination.limit).offset(pagination.offset)).all()
    return {
        "items": [{
            "id": str(event.id), "action": event.action, "resource_type": event.resource_type,
            "resource_id": str(event.resource_id) if event.resource_id else None,
            "actor_user_id": str(event.user_id) if event.user_id else None,
            "actor_name": user.name if user else None,
            "created_at": event.created_at, "old_value": event.old_value, "new_value": event.new_value,
        } for event, user in rows],
        "total": total, "limit": pagination.limit, "offset": pagination.offset,
    }


@router.get("/{source_id}/research-projects")
def list_source_research_projects(
    source_id: UUID,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List visible research projects whose task provenance references this source or its derived evidence."""
    from sqlalchemy import and_, func, or_, select
    from app.models.document import Document
    from app.models.enums import ResearchReferenceType
    from app.models.evidence import Evidence
    from app.models.research_project import ResearchProject
    from app.models.research_task import ResearchTask
    from app.models.research_task_reference import ResearchTaskReference
    from app.schemas.research_project import ResearchProjectRead
    from app.security.chat_ownership import readable_research_project_clause

    source = source_service.get_source_or_404(
        db, source_id=source_id, organization_id=current_user.organization_id, user_id=current_user.id,
    )
    document_ids = select(Document.id).where(
        Document.organization_id == current_user.organization_id, Document.source_id == source.id,
    )
    evidence_ids = select(Evidence.id).where(
        Evidence.organization_id == current_user.organization_id, Evidence.source_id == source.id,
    )
    reference_filter = or_(
        and_(ResearchTaskReference.reference_type == ResearchReferenceType.SOURCE,
             ResearchTaskReference.reference_id == source.id),
        and_(ResearchTaskReference.reference_type == ResearchReferenceType.DOCUMENT,
             ResearchTaskReference.reference_id.in_(document_ids)),
        and_(ResearchTaskReference.reference_type == ResearchReferenceType.EVIDENCE,
             ResearchTaskReference.reference_id.in_(evidence_ids)),
    )
    stmt = (select(ResearchProject)
            .join(ResearchTask, ResearchTask.research_project_id == ResearchProject.id)
            .join(ResearchTaskReference, ResearchTaskReference.research_task_id == ResearchTask.id)
            .where(
                ResearchProject.organization_id == current_user.organization_id,
                ResearchTask.organization_id == current_user.organization_id,
                ResearchTaskReference.organization_id == current_user.organization_id,
                reference_filter, readable_research_project_clause(current_user.id),
            ).distinct())
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    projects = db.scalars(stmt.order_by(ResearchProject.updated_at.desc(), ResearchProject.id)
                          .limit(pagination.limit).offset(pagination.offset)).unique().all()
    return {
        "items": [ResearchProjectRead.model_validate(item).model_dump(mode="json") for item in projects],
        "total": total, "limit": pagination.limit, "offset": pagination.offset,
    }


@router.get("/{source_id}/knowledge-gaps")
def list_source_knowledge_gaps(
    source_id: UUID,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List gaps for knowledge objects with claims backed by evidence from this source."""
    from sqlalchemy import func, select
    from sqlalchemy.orm import joinedload
    from app.models.claim import Claim
    from app.models.claim_evidence import ClaimEvidence
    from app.models.evidence import Evidence
    from app.models.knowledge_gap import KnowledgeGap
    from app.schemas.knowledge_gap import KnowledgeGapRead
    from app.security.chat_ownership import readable_knowledge_gap_clause

    source = source_service.get_source_or_404(
        db, source_id=source_id, organization_id=current_user.organization_id, user_id=current_user.id,
    )
    linked_claims = (select(ClaimEvidence.claim_id)
                     .join(Evidence, Evidence.id == ClaimEvidence.evidence_id)
                     .where(
                         ClaimEvidence.organization_id == current_user.organization_id,
                         Evidence.organization_id == current_user.organization_id,
                         Evidence.source_id == source.id,
                     ))
    stmt = (select(KnowledgeGap)
            .join(Claim, Claim.knowledge_object_id == KnowledgeGap.knowledge_object_id)
            .where(
                KnowledgeGap.organization_id == current_user.organization_id,
                Claim.organization_id == current_user.organization_id,
                Claim.id.in_(linked_claims),
                readable_knowledge_gap_clause(current_user.id),
            ).distinct())
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    gaps = db.execute(stmt.options(joinedload(KnowledgeGap.knowledge_object))
                      .order_by(KnowledgeGap.updated_at.desc(), KnowledgeGap.id)
                      .limit(pagination.limit).offset(pagination.offset)).scalars().unique().all()
    return {
        "items": [KnowledgeGapRead.model_validate(item).model_dump(mode="json") for item in gaps],
        "total": total, "limit": pagination.limit, "offset": pagination.offset,
    }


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
    return source_service.set_archived(db, source=source, actor_user_id=current_user.id, archived=False)


@router.delete("/{source_id}", status_code=204)
def delete_source(
    source_id: UUID,
    current_user: User = Depends(require_roles(UserRole.OWNER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a source and its documents; owner or admin only. 409 while evidence, publication citations or research
    dependencies use it (V5-source-detail-delete)."""
    source = source_service.get_source_or_404(db, source_id=source_id, organization_id=current_user.organization_id,
                                             user_id=current_user.id)
    source_service.delete_source(db, source=source, actor_user_id=current_user.id)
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
