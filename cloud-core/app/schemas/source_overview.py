"""Source overview contract: sources with the status and counts the Sources
list shows per row. Plain counts only; no composite score (ADR-024)."""

from datetime import date, datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel

from app.schemas.source import SourceRead


class SourceDerivedStatus(str, Enum):
    # Derived from the source's documents and content_access; see
    # source_overview_service for the rules and their order.
    FAILED = "failed"
    PROCESSING = "processing"
    COMPLETED = "completed"
    ABSTRACT_ONLY = "abstract_only"
    REFERENCE_ONLY = "reference_only"


class SourceOverviewSort(str, Enum):
    UPDATED = "updated"
    NAME = "name"
    # claims and evidence sort descending, then most recently active.
    CLAIMS = "claims"
    EVIDENCE = "evidence"


class SourceProcessingReportStatus(str, Enum):
    # Whether the source's findings are used in the knowledge base under the
    # current publication-integrity policy (master prompt section 20.7).
    USED = "used"
    NOT_USED = "not_used"
    NOT_USED_RETRACTED = "not_used_retracted"
    NOT_USED_REVIEW_REQUIRED = "not_used_review_required"
    NOT_USED_VERIFICATION_PENDING = "not_used_verification_pending"


class SourceCounts(BaseModel):
    documents: int
    # Distinct knowledge objects and claims behind the source's evidence
    # (evidence -> claim_evidence -> claims).
    knowledge_objects: int
    claims: int
    evidence: int


class SourceOverviewItem(SourceRead):
    counts: SourceCounts
    derived_status: SourceDerivedStatus
    # Publication-integrity report status (section 20.7): a retracted source is
    # NOT_USED_RETRACTED even when its documents were fully processed.
    report_status: SourceProcessingReportStatus
    publication_integrity_status: str
    scientific_evidence_eligible: bool
    # The later of the source's own updated_at and its newest document's.
    last_activity_at: datetime
    # Sum over the source's documents; null when none has a size.
    file_size: int | None
    # Only for a source with exactly one document: that document's original
    # file type when a conversion recorded it, else the document's own.
    mime_type: str | None


class SourceOverviewPage(BaseModel):
    items: list[SourceOverviewItem]
    total: int
    limit: int
    offset: int
    # Per derived status, after search and source_type but before the status
    # filter and paging, so the filter can show what each choice would return.
    counts_by_status: dict[SourceDerivedStatus, int]


class SourceProcessingReportItem(BaseModel):
    """One source's processing report (master prompt section 20.7): processing
    status plus publication status, exclusion reason, verification source and
    verification timestamp."""

    source_id: UUID
    title: str
    source_type: str
    author: str | None
    journal: str | None
    publisher: str | None
    publication_year: int | None
    doi: str | None
    pmid: str | None
    isbn: str | None
    registration_method: str | None
    processing_status: SourceDerivedStatus
    report_status: SourceProcessingReportStatus
    exclusion_reason: str | None
    publication_integrity_status: str
    scientific_evidence_eligible: bool
    verification_source: str | None
    verification_sources: list[str]
    verification_timestamp: datetime | None
    retraction_date: date | None
    retraction_reason: str | None
    retraction_notice_url: str | None
    restricted_contextual_use: bool
    restricted_methodological_use: bool
    evidence: int
    last_activity_at: datetime


class SourceProcessingReportPage(BaseModel):
    items: list[SourceProcessingReportItem]
    total: int
    limit: int
    offset: int
    counts_by_report_status: dict[SourceProcessingReportStatus, int]
