"""Explicit rechecks of previously used URLs, independent of current search rankings."""
import json
import os
import re
import unicodedata
import difflib
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.ai_center import AIJob, AIJobItem
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.knowledge_web_search import KnowledgeWebSearchResult as Result, KnowledgeWebSearchRun as Run
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.services import knowledge_update_tracking as tracking

PROVIDER = "saved_urls"
NORMALIZATION_VERSION = "nfc-lf-trim-v1"


def normalize_content(text: str) -> str:
    """Versioned normalization used only as an additional comparison view.

    Exact source text and the original byte hash remain available; this
    deliberately does not collapse internal whitespace or punctuation.
    """
    value = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    return "\n".join(line.rstrip() for line in value.split("\n")).strip()


def content_components(text: str) -> dict[str, list[dict]]:
    """Hash every paragraph, heading, sentence, and table row in order."""
    value = normalize_content(text)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", value) if p.strip()]
    lines = value.splitlines()
    headings = [line.strip() for index, line in enumerate(lines)
                if re.match(r"^\s{0,3}#{1,6}\s+", line)
                or (line.strip() and index + 1 < len(lines)
                    and re.fullmatch(r"\s{0,3}(?:[-=]){3,}\s*", lines[index + 1]))]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟。])\s+", value) if s.strip()]
    table_rows = [line.strip() for line in value.splitlines()
                  if (line.count("|") >= 2 or "\t" in line)]

    def entries(values: list[str], kind: str) -> list[dict]:
        return [{"position": index, "hash": sha256(
            f"{NORMALIZATION_VERSION}:{kind}:".encode() + item.encode("utf-8")
        ).hexdigest(), "text": item, "critical_tokens": critical_tokens(item)}
                for index, item in enumerate(values)]

    return {
        "paragraph": entries(paragraphs, "paragraph"),
        "heading": entries(headings, "heading"),
        "sentence": entries(sentences, "sentence"),
        "table_row": entries(table_rows, "table_row"),
    }


def critical_tokens(text: str) -> list[str]:
    """Keep numeric, unit, date, negation, and qualifier changes reviewable."""
    # Match complete dates before the general numeric expression. With the
    # alternatives reversed, regex leftmost-first matching splits ISO dates
    # into separate numbers and loses the exact date change from the review.
    matches = re.findall(
        r"(?iu)\b\d{1,4}[-/]\d{1,2}(?:[-/]\d{1,4})?\b|"
        r"\b\d+(?:[.,]\d+)?\s*(?:%|[a-z]{1,12})?\b",
        text,
    )
    terms = re.findall(
        r"(?iu)\b(?:not|no|never|cannot|can't|must|may|might|only|except|unless|at least|at most|more than|less than|between|approximately|about|نمی\w*|نیست|نبود|هرگز|مگر|فقط|حداقل|حداکثر|بیشتر|کمتر|تقریباً|حدود)\b",
        text,
    )
    return sorted(set([item.strip() for item in matches if item.strip()] + terms))


def _component_diff(before: list[dict], after: list[dict]) -> dict:
    old = defaultdict(list)
    new = defaultdict(list)
    for item in before:
        old[item["hash"]].append(item)
    for item in after:
        new[item["hash"]].append(item)
    old_counts, new_counts = Counter({k: len(v) for k, v in old.items()}), Counter({k: len(v) for k, v in new.items()})
    removed_hashes = old_counts - new_counts
    added_hashes = new_counts - old_counts
    moved = []
    for key in old.keys() & new.keys():
        old_positions = [item["position"] for item in old[key]]
        new_positions = [item["position"] for item in new[key]]
        if old_positions != new_positions:
            moved.append({"hash": key, "from": old_positions, "to": new_positions})
    old_hashes = {item["hash"] for item in before}
    new_hashes = {item["hash"] for item in after}
    modified = []
    for index in range(min(len(before), len(after))):
        prior, current = before[index], after[index]
        if prior["hash"] != current["hash"] and prior["hash"] not in new_hashes and current["hash"] not in old_hashes:
            modified.append({"from": prior["position"], "to": current["position"],
                             "before": prior, "after": current})
            removed_hashes[prior["hash"]] -= 1
            added_hashes[current["hash"]] -= 1
    removed = [item for key, count in removed_hashes.items() if count > 0 for item in old[key][:count]]
    added = [item for key, count in added_hashes.items() if count > 0 for item in new[key][:count]]
    return {"added": added, "removed": removed, "modified": modified, "relocated": moved,
            "added_count": sum(added_hashes.values()), "removed_count": sum(removed_hashes.values())}


def artifact_fingerprints(db, *, organization_id: UUID, document_id: UUID, conversion_id: UUID | None) -> dict:
    """Fingerprint persisted extraction artifacts without sampling or similarity cutoffs."""
    from app.models.document_artifact import DocumentAsset, DocumentTable
    from app.models.document_element import DocumentElement

    def digest(values):
        output = []
        for value in values:
            encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
            output.append(sha256(encoded.encode("utf-8")).hexdigest())
        return output

    elements = db.execute(select(DocumentElement.element_type, DocumentElement.page,
        DocumentElement.reading_order, DocumentElement.text, DocumentElement.normalized_text,
        DocumentElement.attributes, DocumentElement.bbox, DocumentElement.method).where(
        DocumentElement.organization_id == organization_id, DocumentElement.document_id == document_id,
        DocumentElement.conversion_id == conversion_id,
    ).order_by(DocumentElement.reading_order, DocumentElement.id)).all() if conversion_id else []
    tables = db.execute(select(DocumentTable.page_number, DocumentTable.position, DocumentTable.headers,
        DocumentTable.rows, DocumentTable.markdown, DocumentTable.extraction_strategy).where(
        DocumentTable.organization_id == organization_id, DocumentTable.document_id == document_id,
        DocumentTable.conversion_id == conversion_id,
    ).order_by(DocumentTable.page_number, DocumentTable.position, DocumentTable.id)).all() if conversion_id else []
    assets = db.execute(select(DocumentAsset.page_number, DocumentAsset.source_hash, DocumentAsset.status,
        DocumentAsset.ocr_status, DocumentAsset.ocr_text, DocumentAsset.vision_description,
        DocumentAsset.error).where(
        DocumentAsset.organization_id == organization_id, DocumentAsset.document_id == document_id,
        DocumentAsset.conversion_id == conversion_id,
    ).order_by(DocumentAsset.page_number, DocumentAsset.asset_id, DocumentAsset.id)).all() if conversion_id else []
    return {
        "element": digest([list(row) for row in elements]),
        "table": digest([list(row) for row in tables]),
        "asset": digest([list(row) for row in assets]),
    }


def validation_request(previous: dict, *, strict_exhaustive: bool = True,
                       now: datetime | None = None) -> dict:
    """Choose conditional or full retrieval with explicit, testable reasons."""
    now = now or datetime.now(timezone.utc)
    interval = max(1, int(os.getenv("AIOL_REFRESH_FULL_FETCH_EVERY", "5")))
    max_age_hours = max(1, int(os.getenv("AIOL_REFRESH_VALIDATOR_MAX_AGE_HOURS", "168")))
    etag = previous.get("etag")
    last_modified = previous.get("last_modified")
    retrieved_at = previous.get("retrieved_at")
    age = None
    if retrieved_at:
        try:
            parsed = datetime.fromisoformat(str(retrieved_at).replace("Z", "+00:00"))
            age = now - parsed
        except (TypeError, ValueError):
            pass
    strong_etag = bool(etag and not str(etag).strip().lower().startswith("w/"))
    reliable = bool(strong_etag or last_modified)
    force = strict_exhaustive or not reliable or age is None or age > timedelta(hours=max_age_hours)
    count = int(previous.get("validation_count", 0) or 0) + 1
    if count % interval == 0:
        force = True
    if strict_exhaustive:
        reason = "strict_exhaustive"
    elif not reliable:
        reason = "missing_or_weak_validators"
    elif age is None or age > timedelta(hours=max_age_hours):
        reason = "stale_validators"
    elif count % interval == 0:
        reason = "periodic_full_verification"
    else:
        reason = "conditional_validation"
    return {"force_unconditional": force, "etag": None if force else etag,
            "last_modified": None if force else last_modified,
            "reason": reason, "validation_count": count}


def prior_urls(db: Session, org: UUID, user: UUID, knowledge: UUID):
    # Include previous imports even if their extraction failed or never reached KTP.
    imports = select(Result.source_id).join(Run, Run.id == Result.run_id).where(
        Run.organization_id == org, Run.owner_user_id == user, Run.knowledge_object_id == knowledge,
        Result.organization_id == org, Result.ingestion_job_id.is_not(None),
    )
    used = select(Document.source_id).join(AIJobItem, AIJobItem.document_id == Document.id).join(
        AIJob, AIJob.id == AIJobItem.job_id
    ).where(Document.organization_id == org, AIJobItem.organization_id == org,
            AIJob.organization_id == org, AIJob.knowledge_object_id == knowledge,
            AIJob.output_contract == "ktp_v1")
    return db.execute(select(Source.id, Source.url, Source.title).where(
        Source.organization_id == org, Source.owner_user_id == user,
        Source.archived_at.is_(None), Source.url.is_not(None),
        Source.id.in_(imports) | Source.id.in_(used),
    ).order_by(Source.id))


def baselines(db, run, ids):
    """Use only completed extractions for this knowledge. Never trust an intervening failed read."""
    if not ids:
        return {}
    completed = tracking.completed_document_fingerprints(
        db, organization_id=run.organization_id, knowledge_object_id=run.knowledge_object_id)
    rows = db.execute(select(
        Document.id, Document.source_id, Document.title, Document.language, Document.content_hash, Document.content,
        Source.title.label("source_title"), DocumentConversion.id.label("conversion_id"),
        DocumentConversion.output_hash, DocumentConversion.source_hash, DocumentConversion.warnings,
        DocumentConversion.created_at, DocumentConversion.converter_name, DocumentConversion.converter_version,
        DocumentConversion.conversion_options,
    ).join(Source, Source.id == Document.source_id).outerjoin(DocumentConversion, and_(
        DocumentConversion.document_id == Document.id, DocumentConversion.organization_id == run.organization_id,
        DocumentConversion.is_current.is_(True),
    )).where(Document.organization_id == run.organization_id, Source.organization_id == run.organization_id,
             Source.owner_user_id == run.owner_user_id, Source.archived_at.is_(None),
             Document.source_id.in_(ids)).order_by(Document.created_at.desc(), Document.id))
    prior = {}
    for row in rows:
        if row.source_id in prior or row.id not in completed:
            continue
        fp = tracking.source_document_fingerprint(
            source_id=row.source_id, source_title=row.source_title, document_id=row.id,
            document_title=row.title, language=row.language, content_hash=row.content_hash, content=None,
            conversion_id=row.conversion_id, conversion_output_hash=row.output_hash,
            prompt_version=tracking.EXTRACTION_PROMPT_VERSION)
        prior[row.source_id] = {
            "document_id": str(row.id), "language": row.language,
            "text": row.content_hash if fp in completed[row.id] else None,
            "raw": row.source_hash if fp in completed[row.id] else None,
            "normalized_text_hash": sha256(normalize_content(row.content or "").encode("utf-8")).hexdigest(),
            "conversion_id": str(row.conversion_id) if row.conversion_id else None,
            "etag": (row.warnings or {}).get("url_provenance", {}).get("etag"),
            "last_modified": (row.warnings or {}).get("url_provenance", {}).get("last_modified"),
            "retrieved_at": (row.warnings or {}).get("url_provenance", {}).get("retrieved_at"),
            "validation_count": (row.warnings or {}).get("url_provenance", {}).get("validation_count", 0),
            "parser": {"name": row.converter_name, "version": row.converter_version,
                       "options": row.conversion_options or {}},
        }
    return prior


def compare(previous, text, raw, *, previous_text: str | None = None,
            before_artifacts: dict | None = None, after_artifacts: dict | None = None):
    if not text or not text.strip():
        return {"state": "unreadable"}
    digest = sha256(text.encode("utf-8")).hexdigest()
    normalized_digest = sha256(normalize_content(text).encode("utf-8")).hexdigest()
    text_changes = {}
    if previous_text is not None:
        old_parts, new_parts = content_components(previous_text), content_components(text)
        text_changes = {kind: _component_diff(old_parts[kind], new_parts[kind])
                        for kind in old_parts}
    artifact_changes = {}
    if before_artifacts is not None and after_artifacts is not None:
        artifact_changes = {
            name: _component_diff(
                [{"position": i, "hash": value, "text": ""} for i, value in enumerate(before_artifacts.get(name, []))],
                [{"position": i, "hash": value, "text": ""} for i, value in enumerate(after_artifacts.get(name, []))],
            ) for name in sorted(set(before_artifacts) | set(after_artifacts))
        }
    has_artifact_change = any(value["added_count"] or value["removed_count"] or value["modified"] or value["relocated"]
                              for value in artifact_changes.values())
    if not previous.get("text"):
        state = "unverified"
    elif digest != previous["text"]:
        state = "formatting_changed" if normalized_digest == previous.get("normalized_text_hash") else "text_changed"
    elif not raw or not previous.get("raw"):
        state = "text_equal_only"
    elif raw != previous["raw"]:
        state = "non_text_changed" if has_artifact_change else "raw_changed"
    elif has_artifact_change:
        state = "extraction_changed"
    else:
        state = "unchanged"
    return {
        "state": state, "text": digest, "normalized_text": normalized_digest,
        "normalization_version": NORMALIZATION_VERSION, "raw": raw,
        "text_components": text_changes, "artifact_components": artifact_changes,
        # Exact diffs are deterministic. Any semantic interpretation of changed
        # prose still needs review, so no changed sentence is silently treated
        # as equivalent by a similarity score.
        "semantic_review_required": state in ("text_changed", "formatting_changed", "raw_changed",
                                                "non_text_changed", "extraction_changed", "text_equal_only"),
    }


def outcome_id(job):
    try:
        return UUID(str(((job.payload or {}).get("result") or {}).get("document_id")))
    except ValueError:
        return None


def outcomes(db, run, items):
    ids = [item.ingestion_job_id for item in items if item.ingestion_job_id]
    if not ids:
        return {}
    jobs = db.scalars(select(SyncJob).where(
        SyncJob.organization_id == run.organization_id, SyncJob.owner_user_id == run.owner_user_id,
        SyncJob.id.in_(ids)))
    return {job.id: (outcome_id(job), (job.payload or {}).get("refresh_check", {}).get("state"),
                     (job.payload or {}).get("refresh_check")) for job in jobs}


def summary(db, run):
    """Whole-run inventory. Search snippets and fetched content are counted separately."""
    from sqlalchemy import func
    from app.models.ai_center import AIJobItem

    check = SyncJob.payload["refresh_check"]["state"].as_string()
    rows = db.execute(select(Result.import_status, Result.comparison_state, Result.selected, check,
                            func.count()).select_from(Result).outerjoin(
        SyncJob, and_(SyncJob.id == Result.ingestion_job_id, SyncJob.owner_user_id == run.owner_user_id,
                      SyncJob.organization_id == run.organization_id)
    ).where(Result.organization_id == run.organization_id, Result.run_id == run.id)
      .group_by(Result.import_status, Result.comparison_state, Result.selected, check))
    total = db.scalar(select(func.count()).where(Result.organization_id == run.organization_id,
                                                  Result.run_id == run.id)) or 0
    query_stats = (getattr(run, "discovery_metadata", None) or {}).get("queries", [])
    discovered = sum(int(item.get("results_retrieved", 0) or 0) for item in query_stats) or total
    counts = dict(discovered=discovered, unique=total, selected=0, retrieved=0, unchanged=0, changed=0,
                  new=0, fully_analyzed=0, partially_analyzed=0, inaccessible=0, failed=0,
                  used=0, pending=0, review=0)
    for status, comparison, selected, outcome, count in rows:
        if selected:
            counts["selected"] += count
        if comparison == "new":
            counts["new"] += count
        if status in ("failed", "rejected"):
            counts["failed"] += count
        elif status != "succeeded":
            counts["pending"] += count
        else:
            counts["retrieved"] += count
            if outcome in ("text_changed", "formatting_changed", "non_text_changed", "extraction_changed"):
                counts["changed"] += count
            elif outcome == "unchanged":
                counts["unchanged"] += count
            else:
                counts["review"] += count
        if outcome in ("inaccessible", "blocked", "deleted"):
            counts["inaccessible"] += count

    update_job_id = getattr(run, "knowledge_update_job_id", None)
    if update_job_id:
        analyzed = db.execute(select(AIJobItem.source_id, AIJobItem.status).where(
            AIJobItem.organization_id == run.organization_id, AIJobItem.job_id == update_job_id,
            AIJobItem.source_id.is_not(None),
        )).all()
        used_sources = {source_id for source_id, _status in analyzed}
        result_sources = db.scalars(select(Result.source_id).where(
            Result.organization_id == run.organization_id, Result.run_id == run.id,
            Result.source_id.is_not(None),
        )).all()
        counts["used"] = len(used_sources & set(result_sources))
        counts["fully_analyzed"] = sum(status == "completed" for _source_id, status in analyzed)
        counts["partially_analyzed"] = sum(status in ("pending", "failed") for _source_id, status in analyzed)
    return counts
