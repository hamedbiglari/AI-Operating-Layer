"""
URL ingestion (P12-07, ADR-072).

WHAT WAS WRONG

`app/ingestion/url_source.py` contained a complete, careful SSRF
implementation — scheme and port allow-lists, per-hop redirect validation,
DNS resolution with every resolved address checked, connection pinned to
the validated IP, streamed size enforcement — and **nothing called it**. A
security control that no code path reaches protects nothing.

THE SHAPE

    POST /documents/ingest-url
      -> validate + tenant-check source        (HTTP, bounded)
      -> create job                            (durable)
      -> 202 + job_id
                                worker -> fetch (SSRF-guarded)
                                       -> retain original (P12-01)
                                       -> conversion pipeline

The fetch runs in the WORKER, not the request. That is not only about
latency: a fetch in the request handler makes the API itself the SSRF
probe, and its timing observable to the caller. Moving it behind a job
means a caller learns only that a job failed, not how long a connection
took — which is the difference between a rejection and a port scanner.

IDEMPOTENCY is tenant-scoped and keyed on the NORMALIZED url plus the
source, never on the URL alone: two organizations ingesting the same public
article are doing two separate, legitimate things.
"""

from __future__ import annotations

import hashlib
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import SyncJobStatus, SyncJobType
from app.models.source import Source
from app.models.sync_job import SyncJob


def normalize_url(url: str) -> str:
    """Canonical form for deduplication.

    Lowercases scheme and host, drops a default port and a trailing empty
    path, and discards the fragment (never sent to a server anyway). The
    query string is PRESERVED verbatim: `?id=1` and `?id=2` are different
    documents, and normalising them together would silently merge them.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{host}:{port}" if port else host
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def url_idempotency_key(
    *, organization_id: UUID, source_id: UUID, normalized_url: str,
    owner_user_id: UUID | None = None,
) -> str:
    """Owner- and source-scoped URL key; the stored key contains no raw URL."""
    owner_scope = str(owner_user_id) if owner_user_id is not None else "legacy"
    material = f"url:{organization_id}:{owner_scope}:{source_id}:{normalized_url}"
    return f"url:{hashlib.sha256(material.encode()).hexdigest()}"


def create_url_ingestion_job(
    db: Session, *, organization_id: UUID, source_id: UUID, owner_user_id: UUID,
    url: str, title: str | None, language: str, enable_ocr: bool = True,
    ocr_languages: str = "eng", idempotency_key: str | None = None,
) -> tuple[SyncJob, bool]:
    """Creates the durable owner-scoped job. No network activity happens here."""
    source = db.execute(select(Source.id).where(
        Source.id == source_id, Source.organization_id == organization_id,
        Source.owner_user_id == owner_user_id, Source.archived_at.is_(None),
    )).scalar_one_or_none()
    if source is None:
        raise ValueError("Source not found for owner.")
    normalized = normalize_url(url)
    key_material = idempotency_key or url_idempotency_key(
        organization_id=organization_id, owner_user_id=owner_user_id,
        source_id=source_id, normalized_url=normalized
    )
    digest = hashlib.sha256(f"{owner_user_id}:{source_id}:{key_material}".encode()).hexdigest()
    key = f"url:{digest}"

    existing = db.execute(select(SyncJob).where(
        SyncJob.organization_id == organization_id,
        SyncJob.owner_user_id == owner_user_id,
        SyncJob.idempotency_key == key,
    )).scalar_one_or_none()
    if existing is not None:
        if idempotency_key and (existing.payload or {}).get("normalized_url") not in (None, normalized):
            raise ValueError("Idempotency key was already used for a different URL.")
        return existing, False
    legacy_key = idempotency_key or hashlib.sha256(
        f"url:{organization_id}:{source_id}:{normalized}".encode()
    ).hexdigest()[:64]
    existing = db.execute(select(SyncJob).where(
        SyncJob.organization_id == organization_id,
        SyncJob.owner_user_id == owner_user_id,
        SyncJob.idempotency_key == legacy_key,
    ).order_by(SyncJob.created_at).limit(1)).scalars().first()
    if existing is not None:
        payload = existing.payload or {}
        if payload.get("source_id") not in (None, str(source_id)):
            raise ValueError("Idempotency key was already used for a different source.")
        if idempotency_key and payload.get("normalized_url") not in (None, normalized):
            raise ValueError("Idempotency key was already used for a different URL.")
        return existing, False

    job = SyncJob(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        site_id=None,
        job_type=SyncJobType.DOCUMENT_INGESTION,
        status=SyncJobStatus.QUEUED,
        idempotency_key=key,
        payload={
            "kind": "url",
            "source_id": str(source_id),
            "owner_user_id": str(owner_user_id),
            "url": url,
            "normalized_url": normalized,
            "title": title,
            "language": language,
            "enable_ocr": enable_ocr,
            "ocr_languages": ocr_languages,
        },
    )
    db.add(job)
    db.flush()
    return job, True


def fetch_and_ingest_url(
    db: Session, *, organization_id: UUID, source_id: UUID, owner_user_id: UUID, url: str,
    title: str | None = None, language: str = "en", enable_ocr: bool = True,
    ocr_languages: str = "eng", sync_job_id: UUID | None = None,
    etag: str | None = None, last_modified: str | None = None,
    force_unconditional: bool = False, validation_count: int | None = None,
) -> dict:
    """Worker-side: fetch through the SSRF guard, then ingest.

    `UrlRejected` is deliberately allowed to propagate as a PERMANENT
    failure signal — a blocked target will be blocked identically on every
    retry, and retrying it would turn a rejection into a slow internal port
    scan."""
    from app.ingestion.url_source import UrlRejected, fetch_url, filename_for
    from app.services import ingestion_service

    source = db.execute(select(Source.id).where(
        Source.id == source_id, Source.organization_id == organization_id,
        Source.owner_user_id == owner_user_id, Source.archived_at.is_(None),
    )).scalar_one_or_none()
    if source is None:
        raise ValueError("Source not found for owner.")
    resource = fetch_url(url, etag=etag, last_modified=last_modified,
                         force_unconditional=force_unconditional)  # SSRF-guarded
    if resource.not_modified:
        from app.models.document import Document
        from app.models.document_artifact import DocumentConversion
        job = db.get(SyncJob, sync_job_id) if sync_job_id else None
        baseline = (job.payload or {}).get("refresh_baseline", {}) if job else {}
        try:
            previous_id = UUID(str(baseline.get("document_id")))
        except (ValueError, TypeError):
            raise UrlRejected("HTTP 304 received without a verified local snapshot", state="failed") from None
        source = db.execute(select(Source).where(
            Source.id == source_id, Source.organization_id == organization_id,
            Source.owner_user_id == owner_user_id, Source.archived_at.is_(None),
        )).scalar_one_or_none()
        document = db.execute(select(Document).where(
            Document.id == previous_id, Document.organization_id == organization_id,
            Document.source_id == source_id,
        )).scalar_one_or_none()
        if source is None or document is None or not (document.content or "").strip():
            raise UrlRejected("HTTP 304 received without a readable owner-scoped snapshot", state="failed")
        conversion = db.execute(select(DocumentConversion).where(
            DocumentConversion.document_id == document.id,
            DocumentConversion.organization_id == organization_id,
            DocumentConversion.is_current.is_(True),
        )).scalar_one_or_none()
        if conversion is None:
            raise UrlRejected("HTTP 304 received without a current extraction snapshot", state="failed")
        warnings = dict(conversion.warnings or {})
        provenance = dict(warnings.get("url_provenance") or {})
        provenance.update({
            "requested_url": url,
            "normalized_url": normalize_url(url),
            "final_url": resource.final_url,
            "redirect_chain": resource.redirects,
            "status_code": 304,
            "etag": resource.etag or etag or provenance.get("etag"),
            "last_modified": resource.last_modified or last_modified or provenance.get("last_modified"),
            "cache_control": resource.cache_control or provenance.get("cache_control"),
            "retrieved_at": resource.retrieved_at,
            "validation_count": validation_count if validation_count is not None else provenance.get("validation_count", 0),
            "validation_result": "not_modified_by_http",
            "resolved_ip": resource.resolved_ip,
        })
        warnings["url_provenance"] = provenance
        conversion.warnings = warnings
        db.commit()
        return {
            "document_id": str(document.id), "conversion_id": str(conversion.id),
            "conversion_status": "extracted", "not_modified": True,
            "http_status": 304, "final_url": resource.final_url,
            "redirects": len(resource.redirects),
        }

    filename = filename_for(resource)

    document, conversion = ingestion_service.persist_source_only(
        db, organization_id=organization_id, actor_user_id=owner_user_id,
        source_id=source_id, filename=filename, data=resource.content,
        title=title or resource.final_url[:200], language=language,
    )

    # URL provenance, recorded on the conversion's warnings/metadata rather
    # than as new columns: it is retrieval context, not conversion identity.
    warnings = dict(conversion.warnings or {})
    warnings["url_provenance"] = {
        "requested_url": url,
        "normalized_url": normalize_url(url),
        "final_url": resource.final_url,
        "redirect_chain": resource.redirects,
        "status_code": resource.status_code,
        "etag": resource.etag,
        "last_modified": resource.last_modified,
        "cache_control": resource.cache_control,
        "retrieved_at": resource.retrieved_at,
        "validation_count": validation_count or 0,
        "validation_result": "full_retrieval",
        "content_length": len(resource.content),
        "content_type": resource.content_type,
        "retrieved_bytes": len(resource.content),
        # The resolved IP is recorded for audit but is NOT echoed to API
        # callers - see the response schema.
        "resolved_ip": resource.resolved_ip,
    }
    conversion.warnings = warnings
    conversion.source_mime_type = resource.content_type
    db.commit()
    db.refresh(conversion)

    result = ingestion_service.process_pending_conversion(
        db, organization_id=organization_id, document_id=document.id,
        conversion_id=conversion.id, enable_ocr=enable_ocr, ocr_languages=ocr_languages,
        sync_job_id=sync_job_id,
    )
    return {
        "document_id": str(document.id),
        "conversion_id": str(conversion.id),
        "final_url": resource.final_url,
        "redirects": len(resource.redirects),
        **result,
    }
