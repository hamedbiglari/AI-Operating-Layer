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
from app.integrations.research.scholarly import ProviderUnavailable, ScholarlyRecord, knowledge_search_providers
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


MAX_SEED_QUERIES_PER_RUN = 5_000
MAX_QUERY_EXPANSIONS_PER_RUN = 20
MAX_QUERIES_PER_RUN = MAX_SEED_QUERIES_PER_RUN + MAX_QUERY_EXPANSIONS_PER_RUN
MAX_QUERY_LENGTH = 600
MAX_RESULTS_PER_QUERY = 200
SEARCH_CHUNK_SIZE = 5
SEARCH_LEASE_MINUTES = 45
MAX_TOTAL_CANDIDATES_PER_RUN = 50_000
MAX_SCHOLAR_RESULTS_PER_QUERY = 20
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
    if len(queries) > MAX_SEED_QUERIES_PER_RUN:
        raise HTTPException(status_code=422, detail=f"A search run may contain at most {MAX_SEED_QUERIES_PER_RUN} distinct source terms")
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
    queries = _queries_for_run(
        db, mode=mode, knowledge=knowledge, gap=gap, supplied=supplied_queries,
    )
    run = KnowledgeWebSearchRun(
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        knowledge_object_id=knowledge.id,
        gap_id=gap.id if gap else None,
        mode=mode,
        provider="federated",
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
            "provider": "federated",
            "provider_set": ["brave", "crossref", "pubmed", "europepmc", "openalex"],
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


def _provider_bucket(statuses: dict, name: str) -> dict:
    return dict(statuses.get(name) or {
        "status": "pending", "queries_searched": 0, "results_received": 0,
        "failures": 0, "last_error": None,
    })


def _safe_scholarly_url(record: ScholarlyRecord) -> str | None:
    if record.doi:
        return f"https://doi.org/{record.doi}"
    if record.pmid:
        return f"https://pubmed.ncbi.nlm.nih.gov/{record.pmid}/"
    if record.pmcid:
        return f"https://europepmc.org/articles/{record.pmcid}"
    candidate = record.landing_url or (record.oa_urls[0] if record.oa_urls else None)
    if not candidate:
        return None
    try:
        parts = urlsplit(candidate)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            return None
        _ = parts.port
    except ValueError:
        return None
    return candidate


def _effective_result_depth(query_count: int, requested_depth: int) -> int:
    depth = max(1, min(int(requested_depth), MAX_RESULTS_PER_QUERY))
    while query_count and depth > 1:
        if (depth + 4 * min(depth, MAX_SCHOLAR_RESULTS_PER_QUERY)) * query_count <= MAX_TOTAL_CANDIDATES_PER_RUN:
            break
        depth -= 1
    return depth


def execute_run(db: Session, *, run_id: UUID) -> dict:
    """Execute one resumable search chunk and persist all provider/result progress."""
    now = datetime.now(timezone.utc)
    run = db.execute(select(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.id == run_id,
    ).with_for_update()).scalar_one_or_none()
    if run is None:
        return {"status": "skipped", "reason": "search session not found"}
    if run.status not in ("queued", "running"):
        return {"status": "skipped", "reason": "search session already completed"}
    if run.status == "running" and run.started_at is not None:
        if (now - run.started_at).total_seconds() < SEARCH_LEASE_MINUTES * 60:
            return {"status": "skipped", "reason": "search session has an active worker"}
    run.status, run.started_at = "running", now
    db.commit()

    queries = list(run.queries or [])
    statuses = {key: dict(value) for key, value in (run.provider_statuses or {}).items()}
    warnings = []
    brave = None
    try:
        brave = BraveSearchProvider(_decrypt_provider_key(db, run.organization_id))
        bucket = _provider_bucket(statuses, "brave")
        if bucket["status"] in ("pending", "not_configured", "unavailable"):
            bucket["status"] = "ready"
        statuses["brave"] = bucket
    except (HTTPException, ValueError) as exc:
        bucket = _provider_bucket(statuses, "brave")
        bucket["status"] = "not_configured"
        bucket["last_error"] = str(getattr(exc, "detail", exc))[:300]
        statuses["brave"] = bucket
        warnings.append("Brave web search is not configured; scholarly catalogs remain available.")

    if not run.expansion_completed:
        budget = min(int(run.query_expansion_limit or 0), MAX_QUERY_EXPANSIONS_PER_RUN,
                     max(0, MAX_QUERIES_PER_RUN - len(queries)))
        seen = {normalize_query(query) for query in queries}
        if brave and budget:
            for index, seed in enumerate(queries):
                if budget <= 0:
                    break
                if len(seed) > 400:
                    continue
                remaining = len(queries) - index
                count = min(MAX_QUERY_EXPANSIONS_PER_RUN, max(1, (budget + remaining - 1) // remaining))
                try:
                    suggestions = brave.suggest(query=seed, country=run.country,
                                                search_lang=run.search_lang, count=count)
                except BraveSearchError as exc:
                    bucket = _provider_bucket(statuses, "brave")
                    bucket["failures"] += 1
                    bucket["last_error"] = str(exc)[:300]
                    if exc.kind == "auth_failed":
                        bucket["status"], brave = "unavailable", None
                    statuses["brave"] = bucket
                    warnings.append("Related-query expansion failed; original terms were retained.")
                    break
                for suggestion in suggestions:
                    value = " ".join(str(suggestion).split()).strip()
                    if not value or len(value) > MAX_QUERY_LENGTH or normalize_query(value) in seen:
                        continue
                    queries.append(value)
                    seen.add(normalize_query(value))
                    budget -= 1
                    if budget <= 0:
                        break
        run.queries, run.expansion_completed = queries, True
        db.commit()

    providers = knowledge_search_providers()
    for provider in providers:
        bucket = _provider_bucket(statuses, provider.name)
        if bucket["status"] == "pending":
            bucket["status"] = "ready"
        statuses[provider.name] = bucket
    effective_depth = _effective_result_depth(len(queries), run.requested_depth)
    run.effective_depth = effective_depth
    if effective_depth < run.requested_depth:
        warnings.append(f"Per-provider depth was bounded to {effective_depth} for this large run.")

    start = min(int(run.processed_query_count or 0), len(queries))
    stop = min(start + SEARCH_CHUNK_SIZE, len(queries))
    gathered = {}

    def add_candidate(url, title, snippet, age, query, provider, position, query_index):
        normalized = normalize_url(url)
        if not normalized.startswith(("https://", "http://")):
            return
        try:
            parsed = urlsplit(normalized)
            if not parsed.hostname:
                return
            _ = parsed.port
        except ValueError:
            return
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        rank = query_index * 100_000 + position
        match = {"query": query, "position": rank, "provider": provider}
        current = gathered.get(digest)
        if current is None:
            gathered[digest] = {
                "url": url, "normalized_url": normalized, "url_hash": digest,
                "title": (title or "")[:1000], "snippet": snippet or "", "page_age": age,
                "position": rank, "matched_queries": [match],
            }
        else:
            if not any(x.get("query") == query and x.get("provider") == provider for x in current["matched_queries"]):
                current["matched_queries"].append(match)
            current["position"] = min(current["position"], rank)
            current["page_age"] = current.get("page_age") or age
            current["snippet"] = current.get("snippet") or snippet or ""
            current["title"] = current.get("title") or (title or "")[:1000]

    for query_index in range(start, stop):
        query = queries[query_index]
        if brave:
            offset, count = 0, 0
            while count < effective_depth:
                page_size = min(20, effective_depth - count)
                try:
                    page = brave.search(query=query, country=run.country, search_lang=run.search_lang,
                                        count=page_size, offset=offset)
                except BraveSearchError as exc:
                    bucket = _provider_bucket(statuses, "brave")
                    bucket["failures"] += 1
                    bucket["last_error"] = str(exc)[:300]
                    if exc.kind in ("auth_failed", "rate_limited"):
                        bucket["status"] = "unavailable" if exc.kind == "auth_failed" else "rate_limited"
                        brave = None
                    statuses["brave"] = bucket
                    warnings.append("Brave web search failed for one or more phrases.")
                    break
                bucket = _provider_bucket(statuses, "brave")
                bucket["queries_searched"] += int(offset == 0)
                bucket["results_received"] += len(page.items)
                statuses["brave"] = bucket
                for item in page.items:
                    add_candidate(item.get("url") or "", item.get("title"),
                        item.get("snippet") or item.get("description"), item.get("page_age"),
                        query, "brave", int(item.get("position") or 0) + offset * 20, query_index)
                    count += 1
                if not page.items or not page.more_results_available or offset >= 9:
                    break
                offset += 1

        for provider_index, provider in enumerate(providers, start=1):
            try:
                records = provider.search(query, limit=min(effective_depth, MAX_SCHOLAR_RESULTS_PER_QUERY))
            except ProviderUnavailable as exc:
                bucket = _provider_bucket(statuses, provider.name)
                bucket["failures"] += 1
                bucket["last_error"] = str(exc)[:300]
                bucket["status"] = "unavailable"
                statuses[provider.name] = bucket
                warnings.append(f"{provider.name} search failed for one or more phrases.")
                continue
            bucket = _provider_bucket(statuses, provider.name)
            bucket["queries_searched"] += 1
            bucket["results_received"] += len(records)
            bucket["status"] = "partial" if bucket["failures"] else "searched"
            statuses[provider.name] = bucket
            for record_index, record in enumerate(records, 1):
                url = _safe_scholarly_url(record)
                if not url:
                    continue
                snippet = record.abstract or " · ".join(x for x in (record.journal, record.year, record.publisher) if x)
                add_candidate(url, record.title, snippet, record.year, query, provider.name,
                              provider_index * 10_000 + record_index, query_index)

    hashes = list(gathered)
    previous_by_hash = {}
    if hashes:
        previous_rows = db.execute(
            select(KnowledgeWebSearchResult, KnowledgeWebSearchRun.created_at)
            .join(KnowledgeWebSearchRun, KnowledgeWebSearchRun.id == KnowledgeWebSearchResult.run_id)
            .where(KnowledgeWebSearchResult.organization_id == run.organization_id,
                   KnowledgeWebSearchRun.knowledge_object_id == run.knowledge_object_id,
                   KnowledgeWebSearchRun.id != run.id,
                   KnowledgeWebSearchResult.url_hash.in_(hashes))
            .order_by(KnowledgeWebSearchRun.created_at.desc(), KnowledgeWebSearchResult.created_at.desc())
        ).all()
        for old, _ in previous_rows:
            previous_by_hash.setdefault(old.url_hash, old)
    saved_by_hash = {}
    urls = [row["url"] for row in gathered.values()]
    if urls:
        for source in db.scalars(select(Source).where(
            Source.organization_id == run.organization_id, Source.owner_user_id == run.owner_user_id,
            Source.url.in_(urls),
        )).all():
            if source.url:
                saved_by_hash.setdefault(url_hash(source.url), source)
    current_by_hash = {}
    if hashes:
        rows = db.scalars(select(KnowledgeWebSearchResult).where(
            KnowledgeWebSearchResult.organization_id == run.organization_id,
            KnowledgeWebSearchResult.run_id == run.id,
            KnowledgeWebSearchResult.url_hash.in_(hashes),
        )).all()
        current_by_hash = {row.url_hash: row for row in rows}
    for item in sorted(gathered.values(), key=lambda x: (x["position"], x["url_hash"])):
        current = current_by_hash.get(item["url_hash"])
        if current:
            merged = list(current.matched_queries or [])
            seen = {(x.get("query"), x.get("provider")) for x in merged}
            merged.extend(x for x in item["matched_queries"] if (x.get("query"), x.get("provider")) not in seen)
            current.matched_queries = merged
            current.position = min(current.position, item["position"])
            current.title = current.title or item["title"]
            current.snippet = current.snippet or item["snippet"]
            continue
        previous = previous_by_hash.get(item["url_hash"])
        saved = saved_by_hash.get(item["url_hash"])
        changed = bool(previous) and ((previous.title or "") != item["title"] or (previous.snippet or "") != item["snippet"])
        comparison = "changed" if changed else "already_saved" if saved else "previously_seen" if previous else "new"
        old_snapshot = None
        if previous:
            old_snapshot = {"url": previous.url, "title": previous.title, "snippet": previous.snippet,
                "found_at": previous.created_at.isoformat() if previous.created_at else None}
        parsed = urlsplit(item["url"])
        db.add(KnowledgeWebSearchResult(
            organization_id=run.organization_id, run_id=run.id,
            url=item["url"], normalized_url=item["normalized_url"], url_hash=item["url_hash"],
            domain=(parsed.hostname or "").lower()[:255] or None, title=item["title"], snippet=item["snippet"],
            page_age=item["page_age"], position=item["position"], matched_queries=item["matched_queries"],
            comparison_state=comparison, previous_result=old_snapshot, source_id=saved.id if saved else None,
        ))

    run.processed_query_count, run.provider_statuses = stop, statuses
    counts = db.execute(select(KnowledgeWebSearchResult.comparison_state, func.count()).where(
        KnowledgeWebSearchResult.organization_id == run.organization_id,
        KnowledgeWebSearchResult.run_id == run.id,
    ).group_by(KnowledgeWebSearchResult.comparison_state)).all()
    by_state = {str(state): int(count) for state, count in counts}
    run.result_count = sum(by_state.values())
    run.new_result_count = by_state.get("new", 0)
    run.previously_seen_count = by_state.get("previously_seen", 0)
    run.changed_result_count = by_state.get("changed", 0)
    run.already_saved_count = by_state.get("already_saved", 0)
    if stop < len(queries):
        run.status, run.started_at, run.completed_at = "queued", None, None
        if warnings:
            run.error_kind = "coverage_warning"
            run.error_message = "; ".join(dict.fromkeys([run.error_message or "", *warnings])).strip("; ")[:2000]
        db.commit()
        return {"status": "queued", "processed_query_count": stop, "query_count": len(queries)}
    for bucket in statuses.values():
        if bucket.get("status") == "ready":
            bucket["status"] = "partial" if bucket.get("failures") else "searched"
        elif bucket.get("failures") and bucket.get("queries_searched"):
            bucket["status"] = "partial"
    run.provider_statuses = statuses
    failed = any(bucket.get("status") in ("unavailable", "rate_limited", "not_configured", "partial")
                 or bucket.get("failures") for bucket in statuses.values())
    messages = list(dict.fromkeys(warnings))
    if statuses.get("brave", {}).get("status") == "not_configured":
        messages.append("Brave web search was not configured; scholarly catalogs were still searched.")
    messages = list(dict.fromkeys(messages))
    run.started_at, run.completed_at = None, datetime.now(timezone.utc)
    if failed or messages:
        run.error_kind = "provider_or_coverage_warning"
        run.error_message = "; ".join(messages)[:2000]
        run.status = "partial" if run.result_count else "failed"
    elif not any(int(bucket.get("queries_searched") or 0) for bucket in statuses.values()):
        run.error_kind, run.error_message, run.status = "provider_unavailable", "No provider completed any query.", "failed"
    else:
        run.error_kind, run.error_message, run.status = None, None, "completed"
    db.commit()
    return {"status": run.status, "result_count": run.result_count,
            "processed_query_count": stop, "query_count": len(queries), "providers": statuses}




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

