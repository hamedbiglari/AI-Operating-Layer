"""Source overview: sources with the status and counts behind the Sources list,
filtered, ordered and paged in one read.

derived_status is the first rule that holds, in this order:

  a. failed          any document's extraction_status is failed
  b. processing      any document is pending or extracting, or its current
                     conversion is pending
  c. completed       the source has documents and every one is extracted
  d. abstract_only   no documents, and content_access is abstract_only
  e. reference_only  no documents, any other content_access

A document's extraction_status already records how its conversion ended
(ingestion_service sets failed when no text came out, extracted when it did,
including OCR rescuing an empty conversion), so the conversion row is read
only for a pending current conversion. A document without a conversion row
(created as text) is judged by extraction_status alone.

The status is a SQL expression, so filtering and ordering by it happen across
all pages, never per page in the browser.
"""

from uuid import UUID

from sqlalchemy import BigInteger, and_, case, cast, distinct, func, literal, select
from sqlalchemy.orm import Session

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.enums import DocumentConversionStatus, DocumentExtractionStatus, EvidenceRelation, EvidenceStatus
from app.models.evidence import Evidence
from app.models.publication_integrity import (
    PublicationIntegrityRecord,
    PublicationIntegrityStatus,
)
from app.models.source import Source
from app.models.knowledge_object import KnowledgeObject
from app.schemas.source_overview import (
    SourceDerivedStatus,
    SourceOverviewSort,
    SourceProcessingReportStatus,
)

COUNT_NAMES = ("documents", "knowledge_objects", "claims", "evidence")

REVIEW_REQUIRED_INTEGRITY_STATUSES = frozenset({
    PublicationIntegrityStatus.EXPRESSION_OF_CONCERN,
    PublicationIntegrityStatus.CORRECTED,
    PublicationIntegrityStatus.STATUS_UNKNOWN,
    PublicationIntegrityStatus.MANUAL_REVIEW_REQUIRED,
})

EXCLUSION_REASONS = {
    SourceProcessingReportStatus.USED: None,
    SourceProcessingReportStatus.NOT_USED: None,
    SourceProcessingReportStatus.NOT_USED_RETRACTED: "retracted_publication",
    SourceProcessingReportStatus.NOT_USED_REVIEW_REQUIRED: "publication_integrity_requires_review",
    SourceProcessingReportStatus.NOT_USED_VERIFICATION_PENDING: "publication_integrity_verification_pending",
}

REPORT_EXCLUSION_INTEGRITY_STATUSES = {
    SourceProcessingReportStatus.NOT_USED_RETRACTED: tuple(s.value for s in (
        PublicationIntegrityStatus.RETRACTED, PublicationIntegrityStatus.PARTIALLY_RETRACTED,
        PublicationIntegrityStatus.WITHDRAWN)),
    SourceProcessingReportStatus.NOT_USED_REVIEW_REQUIRED: tuple(s.value for s in REVIEW_REQUIRED_INTEGRITY_STATUSES),
    SourceProcessingReportStatus.NOT_USED_VERIFICATION_PENDING: (
        PublicationIntegrityStatus.VERIFICATION_PENDING.value, PublicationIntegrityStatus.VERIFICATION_FAILED.value),
}


def processing_exclusion_status(integrity_status: str) -> SourceProcessingReportStatus | None:
    """Return the report's integrity exclusion independently of evidence use."""
    return next((status for status, values in REPORT_EXCLUSION_INTEGRITY_STATUSES.items()
                 if integrity_status in values), None)


def _report_status():
    # This matches recorded use of a verified finding in the owner's claims.
    # Neutral links, drafts, foreign links and mere evidence extraction do not qualify.
    linked_finding = (
        select(Evidence.id)
        .join(ClaimEvidence, ClaimEvidence.evidence_id == Evidence.id)
        .join(Claim, Claim.id == ClaimEvidence.claim_id)
        .join(KnowledgeObject, KnowledgeObject.id == Claim.knowledge_object_id)
        .where(
            Evidence.source_id == Source.id,
            Evidence.organization_id == Source.organization_id,
            ClaimEvidence.organization_id == Source.organization_id,
            Claim.organization_id == Source.organization_id,
            KnowledgeObject.organization_id == Source.organization_id,
            KnowledgeObject.owner_user_id == Source.owner_user_id,
            Evidence.status == EvidenceStatus.VERIFIED,
            ClaimEvidence.relation.in_((EvidenceRelation.SUPPORTS, EvidenceRelation.CONTRADICTS,
                                       EvidenceRelation.MIXED)),
            ClaimEvidence.weight.is_(None) | (ClaimEvidence.weight > 0),
        )
        .correlate(Source)
        .exists()
    )
    return case(
        *((Source.publication_integrity_status.in_(values), literal(status.value))
          for status, values in REPORT_EXCLUSION_INTEGRITY_STATUSES.items()),
        (and_(Source.publication_integrity_status == PublicationIntegrityStatus.NOT_RETRACTED.value,
              Source.scientific_evidence_eligible, linked_finding), literal(SourceProcessingReportStatus.USED.value)),
        else_=literal(SourceProcessingReportStatus.NOT_USED.value),
    )


def _latest_integrity_records(
    db: Session, *, organization_id: UUID, source_ids: list[UUID]
) -> dict[UUID, PublicationIntegrityRecord]:
    if not source_ids:
        return {}
    records = db.execute(
        select(PublicationIntegrityRecord)
        .where(
            PublicationIntegrityRecord.organization_id == organization_id,
            PublicationIntegrityRecord.source_id.in_(source_ids),
        )
        .distinct(PublicationIntegrityRecord.source_id)
        .order_by(PublicationIntegrityRecord.source_id, PublicationIntegrityRecord.verification_timestamp.desc(),
                  PublicationIntegrityRecord.id)
    ).scalars().all()
    return {record.source_id: record for record in records}


def get_overview(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    limit: int,
    offset: int,
    source_id: UUID | None = None,
    search: str | None = None,
    source_type: str | None = None,
    status: SourceDerivedStatus | None = None,
    sort: SourceOverviewSort = SourceOverviewSort.UPDATED,
    include_archived: bool = False,
    report_status: SourceProcessingReportStatus | None = None,
) -> tuple[list[dict], int, dict[SourceDerivedStatus, int]]:
    # At most one current conversion per document (uq_document_conversions_one_current),
    # so the outer join cannot duplicate documents.
    docs = (
        select(
            Document.source_id.label("source_id"),
            func.count().label("documents"),
            func.count().filter(Document.extraction_status == DocumentExtractionStatus.FAILED).label("failed"),
            func.count().filter(
                Document.extraction_status.in_((DocumentExtractionStatus.PENDING, DocumentExtractionStatus.EXTRACTING))
                | (DocumentConversion.conversion_status == DocumentConversionStatus.PENDING)
            ).label("processing"),
            # SUM of a bigint is numeric in Postgres; cast back so the API gets an int.
            cast(func.sum(Document.file_size), BigInteger).label("file_size"),
            func.max(func.coalesce(DocumentConversion.source_mime_type, Document.mime_type)).label("mime_type"),
            func.max(Document.updated_at).label("updated_at"),
        )
        .select_from(Document)
        .outerjoin(DocumentConversion, and_(DocumentConversion.document_id == Document.id,
                                            DocumentConversion.is_current))
        .where(Document.organization_id == organization_id)
        .group_by(Document.source_id)
        .subquery()
    )
    # Evidence with no linked claim still counts as evidence.
    links = (
        select(
            Evidence.source_id.label("source_id"),
            func.count(distinct(Evidence.id)).label("evidence"),
            func.count(distinct(Claim.id)).filter(KnowledgeObject.owner_user_id == user_id).label("claims"),
            func.count(distinct(Claim.knowledge_object_id)).filter(
                KnowledgeObject.owner_user_id == user_id).label("knowledge_objects"),
        )
        .select_from(Evidence)
        .join(Source, Source.id == Evidence.source_id)
        .outerjoin(ClaimEvidence, ClaimEvidence.evidence_id == Evidence.id)
        .outerjoin(Claim, and_(Claim.id == ClaimEvidence.claim_id, Claim.organization_id == organization_id))
        .outerjoin(KnowledgeObject, and_(KnowledgeObject.id == Claim.knowledge_object_id,
                                         KnowledgeObject.organization_id == organization_id))
        .where(Evidence.organization_id == organization_id, Source.owner_user_id == user_id)
        .group_by(Evidence.source_id)
        .subquery()
    )

    col = {
        "documents": func.coalesce(docs.c.documents, 0),
        "knowledge_objects": func.coalesce(links.c.knowledge_objects, 0),
        "claims": func.coalesce(links.c.claims, 0),
        "evidence": func.coalesce(links.c.evidence, 0),
    }
    derived_status = case(
        (docs.c.failed > 0, literal(SourceDerivedStatus.FAILED.value)),
        (docs.c.processing > 0, literal(SourceDerivedStatus.PROCESSING.value)),
        (docs.c.documents > 0, literal(SourceDerivedStatus.COMPLETED.value)),
        (Source.content_access == "abstract_only", literal(SourceDerivedStatus.ABSTRACT_ONLY.value)),
        else_=literal(SourceDerivedStatus.REFERENCE_ONLY.value),
    )
    # GREATEST ignores NULL, so a source without documents keeps its own updated_at.
    last_activity_at = func.greatest(Source.updated_at, docs.c.updated_at)
    mime_type = case((docs.c.documents == 1, docs.c.mime_type), else_=None)
    report_status_column = _report_status()

    query = (
        select(Source)
        .where(Source.organization_id == organization_id, Source.owner_user_id == user_id)
        .outerjoin(docs, docs.c.source_id == Source.id)
        .outerjoin(links, links.c.source_id == Source.id)
        .add_columns(
            *(col[name].label(name) for name in COUNT_NAMES),
            derived_status.label("derived_status"),
            report_status_column.label("report_status"),
            last_activity_at.label("last_activity_at"),
            docs.c.file_size.label("file_size"),
            mime_type.label("mime_type"),
        )
    )
    if source_id:
        query = query.where(Source.id == source_id)      # one source, archived or not (its detail page)
    elif not include_archived:
        query = query.where(Source.archived_at.is_(None))
    if search:
        pattern = f"%{search}%"
        query = query.where(
            Source.title.ilike(pattern) | Source.canonical_title.ilike(pattern) | Source.doi.ilike(pattern)
            | Source.pmid.ilike(pattern) | Source.url.ilike(pattern)
        )
    if source_type:
        query = query.where(Source.source_type == source_type)
    if report_status is not None:
        query = query.where(report_status_column == report_status.value)

    by_status = query.subquery()
    found = dict(db.execute(
        select(by_status.c.derived_status, func.count()).group_by(by_status.c.derived_status)
    ).all())
    counts_by_status = {s: found.get(s.value, 0) for s in SourceDerivedStatus}

    if status:
        query = query.where(derived_status == status.value)
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()

    if sort == SourceOverviewSort.NAME:
        order = (Source.title.asc(),)
    elif sort == SourceOverviewSort.CLAIMS:
        order = (col["claims"].desc(), last_activity_at.desc())
    elif sort == SourceOverviewSort.EVIDENCE:
        order = (col["evidence"].desc(), last_activity_at.desc())
    else:
        order = (last_activity_at.desc(),)
    # The id makes the order total, so offset paging never repeats or skips a row.
    rows = db.execute(query.order_by(*order, Source.id).limit(limit).offset(offset)).all()

    items = [
        {
            "source": row[0],
            "counts": {name: getattr(row, name) for name in COUNT_NAMES},
            "derived_status": row.derived_status,
            "report_status": row.report_status,
            "publication_integrity_status": row[0].publication_integrity_status,
            "scientific_evidence_eligible": bool(row[0].scientific_evidence_eligible),
            "last_activity_at": row.last_activity_at,
            "file_size": row.file_size,
            "mime_type": row.mime_type,
        }
        for row in rows
    ]
    return items, total, counts_by_status


def get_processing_report(
    db: Session,
    *,
    organization_id: UUID,
    user_id: UUID,
    limit: int,
    offset: int,
    source_id: UUID | None = None,
    report_status: SourceProcessingReportStatus | None = None,
) -> tuple[list[dict], int, dict[SourceProcessingReportStatus, int]]:
    """Mandatory source-processing report (master prompt section 20.7).

    Every source in the same scope as the Sources list, with its processing
    status, publication-integrity status and report status (used /
    not_used_retracted / ...), the exclusion reason, and the latest verification
    source and timestamp. Retracted articles are always listed, as
    NOT_USED_RETRACTED, never hidden.
    """
    rows, total, _ = get_overview(
        db, organization_id=organization_id, user_id=user_id, limit=limit, offset=offset, source_id=source_id,
        report_status=report_status, include_archived=True,
    )
    latest = _latest_integrity_records(
        db, organization_id=organization_id, source_ids=[r["source"].id for r in rows],
    )
    items = []
    for row in rows:
        source = row["source"]
        record = latest.get(source.id)
        items.append({
            "source": source,
            "counts": row["counts"],
            "derived_status": row["derived_status"],
            "report_status": row["report_status"],
            "exclusion_reason": EXCLUSION_REASONS[SourceProcessingReportStatus(row["report_status"])],
            "publication_integrity_status": source.publication_integrity_status,
            "scientific_evidence_eligible": bool(source.scientific_evidence_eligible),
            "verification_source": record.verification_source if record else None,
            "verification_sources": _verification_sources(record) if record else [],
            "verification_timestamp": record.verification_timestamp if record else None,
            "retraction_date": record.retraction_date if record else None,
            "retraction_reason": record.retraction_reason if record else None,
            "retraction_notice_url": record.retraction_notice_url if record else None,
            "restricted_contextual_use": bool(source.restricted_contextual_use),
            "restricted_methodological_use": bool(source.restricted_methodological_use),
            "last_activity_at": row["last_activity_at"],
        })

    report_status_column = _report_status()
    grouped = db.execute(
        select(report_status_column, func.count()).select_from(Source)
        .where(Source.organization_id == organization_id, Source.owner_user_id == user_id)
        .group_by(report_status_column)
    ).all()
    counts = {status: 0 for status in SourceProcessingReportStatus}
    for status_value, count in grouped:
        counts[SourceProcessingReportStatus(status_value)] = count
    return items, total, counts


def _verification_sources(record: PublicationIntegrityRecord) -> list[str]:
    """The providers that contributed to a verification record."""
    evidence = record.supporting_evidence or {}
    providers = [name for name in evidence if name != "conflict"]
    if providers:
        return providers
    return [] if record.verification_source in (None, "", "none") else [record.verification_source]
