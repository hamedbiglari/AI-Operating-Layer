"""Provenance: one page of a knowledge object's claims, with every evidence
link, evidence row, source and document behind them, read with a fixed number
of queries however many claims or links the page holds (Rule 17)."""

from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.evidence import Evidence
from app.models.source import Source
from app.services import claim_service, knowledge_service


def _safe_http_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parts = urlsplit(value.strip())
        scheme = parts.scheme.lower()
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if scheme not in {"http", "https"} or not host:
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def _public_url_provenance(conversion: DocumentConversion | None) -> dict | None:
    if conversion is None or not isinstance(conversion.warnings, dict):
        return None
    raw = conversion.warnings.get("url_provenance")
    if not isinstance(raw, dict):
        return None
    result: dict = {}
    for key in ("requested_url", "normalized_url", "final_url"):
        safe_url = _safe_http_url(raw.get(key))
        if safe_url:
            result[key] = safe_url
    redirects = raw.get("redirect_chain")
    if isinstance(redirects, list):
        result["redirect_chain"] = [
            safe_url for item in redirects if (safe_url := _safe_http_url(item))
        ]
    status_code = raw.get("status_code")
    if type(status_code) is int and 100 <= status_code <= 599:
        result["status_code"] = status_code
    content_type = raw.get("content_type")
    if isinstance(content_type, str):
        result["content_type"] = content_type[:200]
    retrieved_bytes = raw.get("retrieved_bytes")
    if type(retrieved_bytes) is int and retrieved_bytes >= 0:
        result["retrieved_bytes"] = retrieved_bytes
    # Deliberately omit resolved_ip: it is internal network audit data.
    return result or None


def get_knowledge_provenance(db: Session, *, ko_id: UUID, org_id: UUID, user_id: UUID,
                             limit: int, offset: int) -> dict:
    ko = knowledge_service.get_knowledge_object_or_404(
        db, object_id=ko_id, organization_id=org_id, user_id=user_id
    )
    claims, total = claim_service.list_claims(
        db,
        organization_id=org_id,
        user_id=user_id,
        knowledge_object_id=ko_id,
        status=None,
        limit=limit,
        offset=offset,
    )

    links = []
    if claims:
        links = db.execute(
            select(ClaimEvidence).join(Evidence, Evidence.id == ClaimEvidence.evidence_id).join(
                Source, Source.id == Evidence.source_id,
            )
            .where(
                ClaimEvidence.organization_id == org_id,
                ClaimEvidence.claim_id.in_([c.id for c in claims]),
                Evidence.organization_id == org_id,
                Source.organization_id == org_id,
                Source.owner_user_id == user_id,
            )
            .order_by(ClaimEvidence.created_at, ClaimEvidence.id)
        ).scalars().all()

    evidence = []
    if links:
        evidence = db.execute(
            select(Evidence).join(Source, Source.id == Evidence.source_id).where(
                Evidence.organization_id == org_id,
                Evidence.id.in_({link.evidence_id for link in links}),
                Source.organization_id == org_id,
                Source.owner_user_id == user_id,
            )
        ).scalars().all()

    element_ids = {e.document_element_id for e in evidence if e.document_element_id}
    element_conversion_by_id: dict[UUID, UUID] = {}
    if element_ids:
        element_rows = db.execute(
            select(DocumentElement.id, DocumentElement.document_id, DocumentElement.conversion_id).where(
                DocumentElement.organization_id == org_id,
                DocumentElement.id.in_(element_ids),
            )
        ).all()
        evidence_document_by_element = {
            e.document_element_id: e.document_id for e in evidence if e.document_element_id
        }
        for element_id, document_id, conversion_id in element_rows:
            if evidence_document_by_element.get(element_id) == document_id:
                element_conversion_by_id[element_id] = conversion_id

    conversion_ids = set(element_conversion_by_id.values())
    conversions_by_id: dict[UUID, DocumentConversion] = {}
    if conversion_ids:
        conversions_by_id = {
            conversion.id: conversion
            for conversion in db.execute(
                select(DocumentConversion).where(
                    DocumentConversion.organization_id == org_id,
                    DocumentConversion.id.in_(conversion_ids),
                )
            ).scalars().all()
        }

    url_provenance_by_evidence: dict[UUID, dict | None] = {}
    for item in evidence:
        conversion_id = element_conversion_by_id.get(item.document_element_id) if item.document_element_id else None
        conversion = conversions_by_id.get(conversion_id) if conversion_id else None
        url_provenance_by_evidence[item.id] = (
            _public_url_provenance(conversion)
            if conversion is not None and conversion.document_id == item.document_id
            else None
        )

    sources = []
    if evidence:
        sources = db.execute(
            select(Source).where(
                Source.organization_id == org_id,
                Source.owner_user_id == user_id,
                Source.id.in_({e.source_id for e in evidence}),
            )
        ).scalars().all()

    documents = []
    document_ids = {e.document_id for e in evidence if e.document_id}
    if document_ids:
        # At most one current conversion per document (uq_document_conversions_one_current),
        # so the outer join cannot duplicate documents.
        documents = db.execute(
            select(Document, DocumentConversion.converter_version)
            .outerjoin(DocumentConversion, and_(DocumentConversion.document_id == Document.id,
                                                DocumentConversion.is_current))
            .where(
                Document.organization_id == org_id,
                Document.source_id.in_({s.id for s in sources}),
                Document.id.in_(document_ids),
            )
        ).all()

    links_by_claim: dict[UUID, list] = {}
    for link in links:
        links_by_claim.setdefault(link.claim_id, []).append({
            "link_id": link.id, "evidence_id": link.evidence_id, "relation": link.relation, "weight": link.weight,
        })

    return {
        "knowledge_object": {"id": ko.id, "canonical_name": ko.canonical_name, "status": ko.status},
        "claims": [
            {
                "id": c.id,
                "predicate": c.predicate,
                "object_value": c.object_value,
                "text": " ".join(v for v in (c.predicate, c.object_value) if v),
                "status": c.status,
                "evidence_strength": c.evidence_strength,
                "links": links_by_claim.get(c.id, []),
            }
            for c in claims
        ],
        "evidence": {
            e.id: {
                "id": e.id, "status": e.status, "directness": e.directness, "basis": e.basis,
                "subject_tested": e.subject_tested, "summary": e.summary, "source_id": e.source_id,
                "document_id": e.document_id, "chunk_id": e.document_chunk_id, "page_number": e.page_number,
                "document_element_id": e.document_element_id,
                "location": (
                    {**e.location, "source_url": _safe_http_url(e.location.get("source_url"))}
                    if isinstance(e.location, dict) and "source_url" in e.location else e.location
                ),
                "study_type": e.study_type, "evidence_strength": e.evidence_strength,
                "extraction_confidence": float(e.extraction_confidence) if e.extraction_confidence is not None else None,
                "human_reviewed": e.human_reviewed, "source_generated": e.source_generated,
                "url_provenance": url_provenance_by_evidence.get(e.id),
            }
            for e in evidence
        },
        "sources": {
            s.id: {"id": s.id, "title": s.title,
                   **({"url": safe_url} if (safe_url := _safe_http_url(s.url)) is not None else {}),
                   "doi": s.doi, "full_text_accessed": s.full_text_accessed}
            for s in sources
        },
        "documents": {
            d.id: {"id": d.id, "title": d.title, "mime_type": d.mime_type, "converter_version": version}
            for d, version in documents
        },
        "total_claims": total,
        "total_evidence": len(evidence),
    }
