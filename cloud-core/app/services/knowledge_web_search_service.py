"""Search, compare, and import web sources for one owned Knowledge Object."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.integrations.web_search.brave import BraveSearchError, BraveSearchProvider
from app.models.ai_center import KnowledgeKeyword
from app.models.document import Document
from app.models.enums import SourceAccessStatus, SourceRightsStatus
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import (
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.source import Source
from app.security import credential_crypto
from app.services import url_ingestion_service
from app.services.audit import record_audit_log


MAX_QUERIES_PER_RUN = 250
MAX_QUERY_LENGTH = 600
MAX_RESULTS_PER_QUERY = 200
MAX_QUERY_EXPANSIONS_PER_RUN = 20
MAX_IMPORT_BATCH = 500
_ID_QUERY_BATCH_SIZE = 5_000


def normalize_query(value: str) -> str:
    return " ".join(value.strip().split()).casefold()


def normalize_url(value: str) -> str:
    """Canonicalize only URL syntax; preserve query parameters that may identify a document."""
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return value.strip()
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        return value.strip()
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{host}:{port}" if port else host
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def url_hash(value: str) -> str:
    return hashlib.sha256(normalize_url(value).encode("utf-8")).hexdigest()


def credential_status(db: Session, *, organization_id: UUID, can_configure: bool) -> dict:
    credential = db.execute(select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == organization_id,
    )).scalar_one_or_none()
    return {
        "provider": "brave",
        "configured": bool(credential and credential.credential_ciphertext),
        "credential_last4": credential.credential_last4 if credential else None,
        "updated_at": credential.updated_at if credential else None,
        "can_configure": can_configure,
    }


def save_credential(
    db: Session, *, organization_id: UUID, actor_user_id: UUID, secret: str,
) -> dict:
    try:
        encrypted = credential_crypto.encrypt(secret)
    except credential_crypto.CredentialKeyMissing:
        raise HTTPException(
            status_code=503,
            detail="Credential encryption is not configured on this server; the search key was not stored.",
        ) from None
    row = db.execute(select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == organization_id,
    )).scalar_one_or_none()
    if row is None:
        row = KnowledgeWebSearchCredential(
            organization_id=organization_id,
            provider="brave",
            credential_ciphertext=encrypted,
            credential_last4=secret[-4:] if len(secret) >= 4 else None,
            configured_by_user_id=actor_user_id,
        )
        db.add(row)
    else:
        row.provider = "brave"
        row.credential_ciphertext = encrypted
        row.credential_last4 = secret[-4:] if len(secret) >= 4 else None
        row.configured_by_user_id = actor_user_id
    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="knowledge_web_search.credential_updated",
        resource_type="knowledge_web_search_credential",
        resource_id=row.id,
        new_value={"provider": "brave", "credential_last4": row.credential_last4},
    )
    db.commit()
    db.refresh(row)
    return credential_status(db, organization_id=organization_id, can_configure=True)


def delete_credential(db: Session, *, organization_id: UUID, actor_user_id: UUID) -> None:
    row = db.execute(select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == organization_id,
    )).scalar_one_or_none()
    if row is None:
        return
    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="knowledge_web_search.credential_deleted",
        resource_type="knowledge_web_search_credential",
        resource_id=row.id,
        old_value={"provider": row.provider, "credential_last4": row.credential_last4},
    )
    db.delete(row)
    db.commit()


def _queries_for_run(
    db: Session,
    *,
    mode: str,
    knowledge: KnowledgeObject,
    gap: KnowledgeGap | None,
    supplied: list[str],
) -> list[str]:
    if mode == "saved_keywords":
        values = db.scalars(select(KnowledgeKeyword.keyword).where(
            KnowledgeKeyword.organization_id == knowledge.organization_id,
            KnowledgeKeyword.knowledge_object_id == knowledge.id,
        ).order_by(KnowledgeKeyword.created_at, KnowledgeKeyword.id)).all()
        raw = [str(value) for value in values if str(value).strip()]
        if not raw:
            raw = [knowledge.canonical_name]
    elif mode == "gap_auto":
        if gap is None:
            raise HTTPException(status_code=422, detail="Automatic gap search needs a knowledge gap")
        raw = [f"{knowledge.canonical_name} {gap.description}".strip()[:MAX_QUERY_LENGTH]]
    else:
        raw = supplied

    queries: list[str] = []
    seen: set[str] = set()
    for item in raw:
        value = " ".join(str(item).split()).strip()
        if not value:
            continue
        if len(value) > MAX_QUERY_LENGTH:
            raise HTTPException(status_code=422, detail=f"Each search query may contain at most {MAX_QUERY_LENGTH} characters")
        key = normalize_query(value)
        if key not in seen:
            queries.append(value)
            seen.add(key)
    if not queries:
        raise HTTPException(status_code=422, detail="Enter at least one search query")
    if len(queries) > MAX_QUERIES_PER_RUN:
        raise HTTPException(status_code=422, detail=f"A search run may contain at most {MAX_QUERIES_PER_RUN} distinct queries")
    return queries


def create_run(
    db: Session,
    *,
    organization_id: UUID,
    owner_user_id: UUID,
    knowledge: KnowledgeObject,
    gap: KnowledgeGap | None,
    mode: str,
    supplied_queries: list[str],
    requested_depth: int,
    query_expansion_limit: int,
    country: str,
    search_lang: str,
) -> KnowledgeWebSearchRun:
    configured = db.execute(select(KnowledgeWebSearchCredential.id).where(
        KnowledgeWebSearchCredential.organization_id == organization_id,
    )).scalar_one_or_none()
    if configured is None:
        raise HTTPException(status_code=503, detail="Online source search is not configured by an administrator")
    queries = _queries_for_run(
        db, mode=mode, knowledge=knowledge, gap=gap, supplied=supplied_queries,
    )
    run = KnowledgeWebSearchRun(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        knowledge_object_id=knowledge.id,
        gap_id=gap.id if gap else None,
        mode=mode,
        provider="brave",
        status="queued",
        queries=queries,
        requested_depth=requested_depth,
        query_expansion_limit=query_expansion_limit,
        country=country,
        search_lang=search_lang,
    )
    db.add(run)
    db.flush()
    record_audit_log(
        db,
        organization_id=organization_id,
        user_id=owner_user_id,
        action="knowledge_web_search.started",
        resource_type="knowledge_web_search_run",
        resource_id=run.id,
        new_value={
            "mode": mode,
            "query_count": len(queries),
            "depth": requested_depth,
            "query_expansion_limit": query_expansion_limit,
            "provider": "brave",
        },
    )
    db.commit()
    db.refresh(run)
    return run


def _run_or_404(db: Session, *, run_id: UUID, organization_id: UUID, user_id: UUID) -> KnowledgeWebSearchRun:
    row = db.execute(select(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.id == run_id,
        KnowledgeWebSearchRun.organization_id == organization_id,
        KnowledgeWebSearchRun.owner_user_id == user_id,
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Search session not found")
    return row


def _decrypt_provider_key(db: Session, organization_id: UUID) -> str:
    credential = db.execute(select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == organization_id,
    )).scalar_one_or_none()
    if credential is None:
        raise HTTPException(status_code=503, detail="Online source search is not configured by an administrator")
    try:
        return credential_crypto.decrypt(credential.credential_ciphertext)
    except credential_crypto.CredentialKeyMissing:
        raise HTTPException(status_code=503, detail="The stored search credential cannot be decrypted with the configured server key") from None


def execute_run(db: Session, *, run_id: UUID) -> dict:
    run = db.execute(select(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.id == run_id,
    ).with_for_update()).scalar_one_or_none()
    if run is None:
        return {"status": "skipped", "reason": "search session not found"}
    if run.status not in ("queued", "running"):
        return {"status": "skipped", "reason": "search session already completed"}
    if run.status == "running" and run.started_at is not None:
        return {"status": "skipped", "reason": "search session already has a worker"}

    run.status = "running"
    run.started_at = datetime.now(timezone.utc)
    db.commit()
    try:
        provider = BraveSearchProvider(_decrypt_provider_key(db, run.organization_id))
    except HTTPException as exc:
        run.status = "failed"
        run.error_kind = "credential_unavailable"
        run.error_message = str(exc.detail)[:1000]
        run.completed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "failed", "reason": run.error_kind}

    gathered: dict[str, dict] = {}
    errors: list[tuple[str, str]] = []
    stop_all = False
    seed_queries = list(run.queries or [])
    queries = list(seed_queries)
    expansion_budget = min(
        int(run.query_expansion_limit or 0),
        MAX_QUERY_EXPANSIONS_PER_RUN,
        max(0, MAX_QUERIES_PER_RUN - len(queries)),
    )
    seen_queries = {normalize_query(query) for query in queries}
    for index, seed_query in enumerate(seed_queries):
        if expansion_budget <= 0:
            break
        if len(seed_query) > 400:
            continue
        remaining_seeds = len(seed_queries) - index
        request_count = min(
            MAX_QUERY_EXPANSIONS_PER_RUN,
            max(1, (expansion_budget + remaining_seeds - 1) // remaining_seeds),
        )
        try:
            suggestions = provider.suggest(
                query=seed_query,
                country=run.country,
                search_lang=run.search_lang,
                count=request_count,
            )
        except BraveSearchError as exc:
            if exc.kind == "auth_failed":
                errors.append(("auth_failed", "Search provider rejected the configured credential."))
                stop_all = True
            else:
                errors.append((
                    "query_expansion",
                    "Related-query expansion was unavailable; original search phrases were retained and searched.",
                ))
            break
        for suggestion in suggestions:
            value = " ".join(str(suggestion).split()).strip()
            if not value or len(value) > MAX_QUERY_LENGTH:
                continue
            key = normalize_query(value)
            if key in seen_queries:
                continue
            queries.append(value)
            seen_queries.add(key)
            expansion_budget -= 1
            if expansion_budget <= 0 or len(queries) >= MAX_QUERIES_PER_RUN:
                break
    run.queries = queries
    db.commit()

    truncated_queries = 0
    for query_index, query in enumerate(queries):
        if stop_all:
            break
        offset = 0
        query_count = 0
        while query_count < run.requested_depth:
            page_size = min(20, run.requested_depth - query_count)
            try:
                page = provider.search(
                    query=query,
                    country=run.country,
                    search_lang=run.search_lang,
                    count=page_size,
                    offset=offset,
                )
            except BraveSearchError as exc:
                errors.append((exc.kind, str(exc)))
                if exc.kind in ("auth_failed", "rate_limited"):
                    stop_all = True
                break
            page_count = len(page.items)
            for item in page.items:
                normalized = normalize_url(item["url"])
                if not normalized.startswith(("https://", "http://")):
                    continue
                try:
                    parsed_url = urlsplit(item["url"])
                    if not parsed_url.hostname:
                        continue
                    _ = parsed_url.port
                except ValueError:
                    continue
                digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
                local_position = offset * 20 + int(item.get("position") or 0)
                item_position = query_index * MAX_RESULTS_PER_QUERY + local_position
                existing = gathered.get(digest)
                query_info = {"query": query, "position": item_position}
                if existing is None:
                    gathered[digest] = {
                        **item,
                        "url": item["url"],
                        "normalized_url": normalized,
                        "url_hash": digest,
                        "position": item_position,
                        "matched_queries": [query_info],
                    }
                else:
                    if query not in [q["query"] for q in existing["matched_queries"]]:
                        existing["matched_queries"].append(query_info)
                    if item_position < existing["position"]:
                        existing["position"] = item_position
                    if item.get("page_age") and not existing.get("page_age"):
                        existing["page_age"] = item["page_age"]
                query_count += 1
            if page_count == 0 or not page.more_results_available:
                break
            if offset >= 9:
                if run.requested_depth >= MAX_RESULTS_PER_QUERY and query_count >= MAX_RESULTS_PER_QUERY:
                    truncated_queries += 1
                break
            offset += 1
        if stop_all:
            break

    if truncated_queries:
        errors.append((
            "provider_result_limit",
            f"{truncated_queries} search phrase(s) reached the provider's 200-result pagination limit.",
        ))

    hashes = list(gathered.keys())
    prior_by_hash: dict[str, KnowledgeWebSearchResult] = {}
    if hashes:
        prior_rows = db.execute(
            select(KnowledgeWebSearchResult, KnowledgeWebSearchRun.created_at)
            .join(KnowledgeWebSearchRun, KnowledgeWebSearchRun.id == KnowledgeWebSearchResult.run_id)
            .where(
                KnowledgeWebSearchResult.organization_id == run.organization_id,
                KnowledgeWebSearchRun.knowledge_object_id == run.knowledge_object_id,
                KnowledgeWebSearchRun.id != run.id,
                KnowledgeWebSearchResult.url_hash.in_(hashes),
            )
            .order_by(KnowledgeWebSearchRun.created_at.desc(), KnowledgeWebSearchResult.created_at.desc())
        ).all()
        for previous, _created_at in prior_rows:
            prior_by_hash.setdefault(previous.url_hash, previous)

    urls = [row["url"] for row in gathered.values()]
    saved_by_hash: dict[str, Source] = {}
    if urls:
        sources = db.scalars(select(Source).where(
            Source.organization_id == run.organization_id,
            Source.owner_user_id == run.owner_user_id,
            Source.url.in_(urls),
        )).all()
        for source in sources:
            if source.url:
                saved_by_hash.setdefault(url_hash(source.url), source)

    new_count = seen_count = changed_count = saved_count = 0
    for item in sorted(gathered.values(), key=lambda value: (value["position"], value["url_hash"])):
        previous = prior_by_hash.get(item["url_hash"])
        saved = saved_by_hash.get(item["url_hash"])
        changed = bool(previous) and (
            (previous.title or "") != (item.get("title") or "")
            or (previous.snippet or "") != (item.get("snippet") or "")
        )
        if changed:
            comparison = "changed"
            changed_count += 1
        elif saved:
            comparison = "already_saved"
            saved_count += 1
        elif previous:
            comparison = "previously_seen"
            seen_count += 1
        else:
            comparison = "new"
            new_count += 1
        parsed = urlsplit(item["url"])
        db.add(KnowledgeWebSearchResult(
            organization_id=run.organization_id,
            run_id=run.id,
            url=item["url"],
            normalized_url=item["normalized_url"],
            url_hash=item["url_hash"],
            domain=(parsed.hostname or "").lower()[:255] or None,
            title=item.get("title") or "",
            snippet=item.get("snippet") or "",
            page_age=item.get("page_age"),
            position=item["position"],
            matched_queries=item["matched_queries"],
            comparison_state=comparison,
            source_id=saved.id if saved else None,
        ))

    run.result_count = len(gathered)
    run.new_result_count = new_count
    run.previously_seen_count = seen_count
    run.changed_result_count = changed_count
    run.already_saved_count = saved_count
    run.completed_at = datetime.now(timezone.utc)
    if errors:
        run.error_kind = errors[0][0]
        run.error_message = "; ".join(dict.fromkeys(message for _, message in errors))[:2000]
        run.status = "partial" if gathered else "failed"
    else:
        run.status = "completed"
    db.commit()
    return {"status": run.status, "result_count": run.result_count, "errors": len(errors)}


def get_run(db: Session, *, run_id: UUID, organization_id: UUID, user_id: UUID) -> KnowledgeWebSearchRun:
    return _run_or_404(db, run_id=run_id, organization_id=organization_id, user_id=user_id)


def list_runs(
    db: Session, *, organization_id: UUID, user_id: UUID, knowledge_object_id: UUID,
    gap_id: UUID | None, limit: int, offset: int,
) -> dict:
    base = select(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.organization_id == organization_id,
        KnowledgeWebSearchRun.owner_user_id == user_id,
        KnowledgeWebSearchRun.knowledge_object_id == knowledge_object_id,
    )
    if gap_id is not None:
        base = base.where(KnowledgeWebSearchRun.gap_id == gap_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(base.order_by(KnowledgeWebSearchRun.created_at.desc(), KnowledgeWebSearchRun.id)
                      .limit(limit).offset(offset)).all()
    return {"items": rows, "total": total, "limit": limit, "offset": offset}


def list_results(
    db: Session, *, run: KnowledgeWebSearchRun, limit: int, offset: int,
) -> dict:
    base = select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.organization_id == run.organization_id,
        KnowledgeWebSearchResult.run_id == run.id,
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    selected = db.scalar(select(func.count()).where(
        KnowledgeWebSearchResult.organization_id == run.organization_id,
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
    )) or 0
    rows = db.scalars(base.order_by(KnowledgeWebSearchResult.position, KnowledgeWebSearchResult.id)
                      .limit(limit).offset(offset)).all()
    status_rows = db.execute(
        select(KnowledgeWebSearchResult.import_status, func.count())
        .where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
            KnowledgeWebSearchResult.selected.is_(True),
        )
        .group_by(KnowledgeWebSearchResult.import_status)
    ).all()
    selected_import_counts = {str(import_status): int(count) for import_status, count in status_rows}
    for import_status in ("not_imported", "queued", "succeeded", "failed", "rejected"):
        selected_import_counts.setdefault(import_status, 0)
    return {
        "items": rows,
        "total": total,
        "selected_count": selected,
        "selected_import_counts": selected_import_counts,
        "limit": limit,
        "offset": offset,
    }


def sync_import_status(db: Session, *, job_id: UUID) -> int:
    """Reflect a terminal URL-ingestion worker outcome in search history."""
    from app.models.sync_job import SyncJob
    from app.models.document import Document

    job = db.get(SyncJob, job_id)
    if job is None:
        return 0
    job_status = getattr(job.status, "value", job.status)
    if job_status in ("queued", "running", "retrying"):
        return 0
    rows = db.scalars(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.ingestion_job_id == job_id,
        KnowledgeWebSearchResult.import_status == "queued",
    )).all()
    documents_by_source: dict[UUID, Document] = {}
    source_ids = {row.source_id for row in rows if row.source_id is not None}
    if job_status in ("succeeded", "completed") and source_ids:
        documents = db.scalars(select(Document).where(
            Document.organization_id == job.organization_id,
            Document.source_id.in_(source_ids),
        ).order_by(Document.created_at.desc(), Document.id)).all()
        for document in documents:
            documents_by_source.setdefault(document.source_id, document)
    for result in rows:
        if job_status in ("succeeded", "completed"):
            document = documents_by_source.get(result.source_id)
            extraction_status = getattr(document.extraction_status, "value", document.extraction_status) if document else None
            if document is None or not (document.content or "").strip() or extraction_status != "extracted":
                result.import_status = "failed"
                result.import_error = (
                    "The source was fetched, but readable text was not extracted. Upload a clearer file, "
                    "provide OCR text or an image, then retry the knowledge update."
                )
            else:
                result.import_status = "succeeded"
                result.import_error = None
        elif job_status in ("failed", "dead_letter", "cancelled", "rejected"):
            result.import_status = "failed" if job_status != "rejected" else "rejected"
            result.import_error = (job.error_message or "The source could not be ingested.")[:1000]
    if rows:
        db.commit()
    return len(rows)


def mark_import_dispatch_failed(db: Session, *, run: KnowledgeWebSearchRun, result_id: UUID) -> None:
    result = db.execute(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.organization_id == run.organization_id,
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.id == result_id,
    )).scalar_one_or_none()
    if result is None:
        return
    result.import_status = "failed"
    result.import_error = "The source reading task could not be queued. Retry the import."
    db.commit()


def set_selection(
    db: Session, *, run: KnowledgeWebSearchRun, result_ids: list[UUID], selected: bool | None,
    select_all: bool | None, select_top_n: int | None = None,
) -> dict:
    if select_all is not None and select_top_n is not None:
        raise HTTPException(status_code=422, detail="Choose one bulk selection mode")
    if select_all is not None:
        db.execute(update(KnowledgeWebSearchResult).where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
        ).values(selected=select_all))
    if select_top_n is not None:
        ranked = select(KnowledgeWebSearchResult.id).where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
        ).order_by(KnowledgeWebSearchResult.position, KnowledgeWebSearchResult.id).limit(select_top_n).subquery()
        db.execute(update(KnowledgeWebSearchResult).where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
        ).values(selected=False))
        db.execute(update(KnowledgeWebSearchResult).where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
            KnowledgeWebSearchResult.id.in_(select(ranked.c.id)),
        ).values(selected=True))
    if result_ids:
        rows = db.scalars(select(KnowledgeWebSearchResult).where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
            KnowledgeWebSearchResult.id.in_(result_ids),
        )).all()
        if len(rows) != len(set(result_ids)):
            raise HTTPException(status_code=404, detail="One or more results do not belong to this search session")
        if selected is None:
            raise HTTPException(status_code=422, detail="Selection state is required for result IDs")
        for row in rows:
            row.selected = selected
    db.commit()
    return list_results(db, run=run, limit=1, offset=0)


def import_selected(
    db: Session, *, run: KnowledgeWebSearchRun, actor_user_id: UUID,
) -> dict:
    from app.ingestion.url_source import UrlRejected, validate_url
    from app.services import source_service

    selected_rows = db.scalars(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.organization_id == run.organization_id,
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
        KnowledgeWebSearchResult.import_status.in_(("not_imported", "failed")),
    ).order_by(KnowledgeWebSearchResult.position, KnowledgeWebSearchResult.id)
      .limit(MAX_IMPORT_BATCH)).all()
    if not selected_rows:
        rejected_count = db.scalar(select(func.count()).where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
            KnowledgeWebSearchResult.selected.is_(True),
            KnowledgeWebSearchResult.import_status == "rejected",
        )) or 0
        return {"items": [], "queued_count": 0, "attempted_count": 0, "remaining_count": 0,
                "rejected_count": rejected_count, "message": "No selected, importable results remain."}

    existing_urls = [row.url for row in selected_rows]
    existing_sources = db.scalars(select(Source).where(
        Source.organization_id == run.organization_id,
        Source.owner_user_id == run.owner_user_id,
        Source.url.in_(existing_urls),
    )).all()
    source_by_hash = {url_hash(source.url): source for source in existing_sources if source.url}
    queued: list[dict] = []
    for result in selected_rows:
        try:
            normalized = normalize_url(result.url)
            validate_url(normalized)
        except (UrlRejected, ValueError) as exc:
            result.import_status = "rejected"
            result.import_error = str(exc)[:1000]
            continue

        source = source_by_hash.get(url_hash(normalized))
        if source is None:
            path = urlsplit(normalized).path.lower()
            source_type = "pdf" if path.endswith(".pdf") else "website"
            source = source_service.create_source(
                db,
                organization_id=run.organization_id,
                source_type=source_type,
                title=(result.title or normalized)[:500],
                author=None,
                url=normalized,
                doi=None,
                pmid=None,
                isbn=None,
                publisher=None,
                publication_date=None,
                access_status=SourceAccessStatus.UNKNOWN,
                rights_status=SourceRightsStatus.UNKNOWN,
                reliability_score=None,
                metadata={
                    "web_search": {
                        "provider": run.provider,
                        "run_id": str(run.id),
                        "result_id": str(result.id),
                        "matched_queries": result.matched_queries or [],
                    }
                },
                actor_user_id=actor_user_id,
                owner_user_id=run.owner_user_id,
                commit=False,
            )
            source_by_hash[url_hash(normalized)] = source

        job, created = url_ingestion_service.create_url_ingestion_job(
            db,
            organization_id=run.organization_id,
            source_id=source.id,
            owner_user_id=run.owner_user_id,
            url=normalized,
            title=(result.title or normalized)[:500],
            language=run.search_lang,
            enable_ocr=True,
            ocr_languages="eng+fas",
            idempotency_key=f"knowledge-web-search:{run.id}:{result.id}",
        )
        result.source_id = source.id
        result.ingestion_job_id = job.id
        result.import_status = "queued"
        result.import_error = None
        queued.append({
            "result_id": str(result.id),
            "source_id": str(source.id),
            "job_id": str(job.id),
            "created": created,
        })

    record_audit_log(
        db,
        organization_id=run.organization_id,
        user_id=actor_user_id,
        action="knowledge_web_search.results_imported",
        resource_type="knowledge_web_search_run",
        resource_id=run.id,
        new_value={"queued_count": len(queued), "result_ids": [item["result_id"] for item in queued]},
    )
    db.commit()
    remaining_count = db.scalar(select(func.count()).where(
        KnowledgeWebSearchResult.organization_id == run.organization_id,
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
        KnowledgeWebSearchResult.import_status.in_(("not_imported", "failed")),
    )) or 0
    rejected_count = db.scalar(select(func.count()).where(
        KnowledgeWebSearchResult.organization_id == run.organization_id,
        KnowledgeWebSearchResult.run_id == run.id,
        KnowledgeWebSearchResult.selected.is_(True),
        KnowledgeWebSearchResult.import_status == "rejected",
    )) or 0
    return {
        "items": queued,
        "queued_count": len(queued),
        "attempted_count": len(selected_rows),
        "remaining_count": remaining_count,
        "rejected_count": rejected_count,
        "batch_limit": MAX_IMPORT_BATCH,
    }


def link_runs_to_update(
    db: Session, *, organization_id: UUID, knowledge_object_id: UUID, document_ids: list[UUID], job_id: UUID,
) -> list[UUID]:
    source_ids: set[UUID] = set()
    for start in range(0, len(document_ids), _ID_QUERY_BATCH_SIZE):
        source_ids.update(db.scalars(select(Document.source_id).where(
            Document.organization_id == organization_id,
            Document.id.in_(document_ids[start:start + _ID_QUERY_BATCH_SIZE]),
            Document.source_id.is_not(None),
        )).all())
    if not source_ids:
        return []
    run_ids: set[UUID] = set()
    source_id_list = list(source_ids)
    for start in range(0, len(source_id_list), _ID_QUERY_BATCH_SIZE):
        run_ids.update(db.scalars(
            select(KnowledgeWebSearchRun.id).join(
                KnowledgeWebSearchResult,
                KnowledgeWebSearchResult.run_id == KnowledgeWebSearchRun.id,
            ).where(
                KnowledgeWebSearchRun.organization_id == organization_id,
                KnowledgeWebSearchRun.knowledge_object_id == knowledge_object_id,
                KnowledgeWebSearchResult.organization_id == organization_id,
                KnowledgeWebSearchResult.source_id.in_(source_id_list[start:start + _ID_QUERY_BATCH_SIZE]),
            ).distinct()
        ).all())
    if run_ids:
        run_id_list = list(run_ids)
        for start in range(0, len(run_id_list), _ID_QUERY_BATCH_SIZE):
            db.execute(update(KnowledgeWebSearchRun).where(
                KnowledgeWebSearchRun.organization_id == organization_id,
                KnowledgeWebSearchRun.knowledge_object_id == knowledge_object_id,
                KnowledgeWebSearchRun.id.in_(run_id_list[start:start + _ID_QUERY_BATCH_SIZE]),
            ).values(knowledge_update_job_id=job_id, knowledge_update_status="queued"))
        db.commit()
    return sorted(run_ids, key=str)


def finalize_linked_update(db: Session, *, organization_id: UUID, job_id: UUID, version_id: UUID | None) -> None:
    db.execute(update(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.organization_id == organization_id,
        KnowledgeWebSearchRun.knowledge_update_job_id == job_id,
    ).values(
        knowledge_version_id=version_id,
        knowledge_update_status="completed_version" if version_id else "completed_no_change",
    ))
    db.flush()


def mark_linked_update_processing(db: Session, *, organization_id: UUID, job_id: UUID) -> None:
    db.execute(update(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.organization_id == organization_id,
        KnowledgeWebSearchRun.knowledge_update_job_id == job_id,
        KnowledgeWebSearchRun.knowledge_update_status == "queued",
    ).values(knowledge_update_status="processing"))
    db.flush()


def mark_linked_update_state(db: Session, *, organization_id: UUID, job_id: UUID, state: str) -> None:
    if state not in {"paused", "blocked", "failed"}:
        return
    db.execute(update(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.organization_id == organization_id,
        KnowledgeWebSearchRun.knowledge_update_job_id == job_id,
        KnowledgeWebSearchRun.knowledge_update_status.in_(
            ("queued", "processing", "paused", "blocked"),
        ),
    ).values(knowledge_update_status=state))
    db.flush()

