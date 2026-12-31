"""Fingerprints and completion state for source-driven Knowledge updates."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ai_center import AIJob, AIJobItem

EXTRACTION_PROMPT_VERSION = "document-claim-extraction-v1"


def source_document_fingerprint(
    *,
    source_id: UUID,
    source_title: str,
    document_id: UUID,
    document_title: str,
    language: str,
    content_hash: str | None,
    content: str | None,
    conversion_id: UUID | None,
    conversion_output_hash: str | None,
    prompt_version: str,
) -> str:
    """Hash every stored input that changes the extraction prompt or evidence body."""
    normalized_content_hash = content_hash or hashlib.sha256((content or "").encode("utf-8")).hexdigest()
    material = {
        "prompt_version": prompt_version,
        "source_id": str(source_id),
        "source_title": source_title,
        "document_id": str(document_id),
        "document_title": document_title,
        "language": language,
        "content_hash": normalized_content_hash,
        "conversion_id": str(conversion_id) if conversion_id else None,
        "conversion_output_hash": conversion_output_hash,
    }
    encoded = json.dumps(material, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def completed_document_fingerprints(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID,
) -> dict[UUID, set[str]]:
    """Return fingerprints only for documents whose every item completed in a finished KTP job."""
    rows = db.execute(
        select(AIJobItem.job_id, AIJobItem.document_id, AIJobItem.status, AIJobItem.input_fingerprint)
        .join(AIJob, AIJob.id == AIJobItem.job_id)
        .where(
            AIJob.organization_id == organization_id,
            AIJob.knowledge_object_id == knowledge_object_id,
            AIJob.output_contract == "ktp_v1",
            AIJob.status.in_(("completed", "completed_with_failures")),
            AIJobItem.organization_id == organization_id,
            AIJobItem.document_id.is_not(None),
        )
    ).all()
    grouped: dict[UUID, dict[UUID, list[tuple[str, str | None]]]] = defaultdict(lambda: defaultdict(list))
    for job_id, document_id, item_status, fingerprint in rows:
        grouped[document_id][job_id].append((item_status, fingerprint))

    completed: dict[UUID, set[str]] = defaultdict(set)
    for document_id, jobs in grouped.items():
        for items in jobs.values():
            fingerprints = {fingerprint for _, fingerprint in items}
            if (all(item_status == "completed" for item_status, _ in items)
                    and None not in fingerprints and len(fingerprints) == 1):
                completed[document_id].update(fingerprints)
    return dict(completed)
