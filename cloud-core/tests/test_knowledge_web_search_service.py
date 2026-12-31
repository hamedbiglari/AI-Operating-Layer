"""Durable search sessions, credential secrecy, selection and import lifecycle."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.enums import SyncJobStatus
from app.models.knowledge_web_search import (
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchResult,
    KnowledgeWebSearchRun,
)
from app.models.knowledge_object import KnowledgeObject
from app.models.source import Source
from app.models.sync_job import SyncJob
from app.services import knowledge_web_search_service as search


def _session(client, db, register_org):
    account = register_org()
    response = client.post("/api/v1/knowledge", headers=account["headers"], json={
        "canonical_name": "Coffee chemistry", "object_type": "topic",
    })
    assert response.status_code == 201, response.text
    knowledge = db.get(KnowledgeObject, uuid.UUID(response.json()["id"]))
    db.add(KnowledgeWebSearchCredential(
        organization_id=knowledge.organization_id, provider="brave",
        credential_ciphertext="encrypted-fixture", credential_last4="cret",
    ))
    db.flush()
    return account, knowledge


def test_credential_lifecycle_and_search_query_validation(client, db_session, register_org, monkeypatch):
    account, knowledge = _session(client, db_session, register_org)
    org_id, actor_id = knowledge.organization_id, knowledge.owner_user_id
    assert search.credential_status(db_session, organization_id=org_id, can_configure=False)["configured"] is True

    import app.security.credential_crypto as crypto
    monkeypatch.setattr(crypto, "encrypt", lambda value: f"cipher::{value}")
    monkeypatch.setattr(crypto, "decrypt", lambda value: value.removeprefix("cipher::"))
    saved = search.save_credential(
        db_session, organization_id=org_id, actor_user_id=actor_id, secret="super-secret-token",
    )
    assert saved["configured"] and saved["credential_last4"] == "oken"
    row = db_session.scalar(select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == org_id,
    ))
    assert row.credential_ciphertext == "cipher::super-secret-token"
    assert "super-secret-token" not in repr(saved)
    assert search._decrypt_provider_key(db_session, org_id) == "super-secret-token"

    run = search.create_run(
        db_session, organization_id=org_id, owner_user_id=actor_id, knowledge=knowledge, gap=None,
        mode="manual_update", supplied_queries=["Coffee   chemistry", " coffee chemistry ", "coffee safety"],
        requested_depth=15, country="us", search_lang="FA",
    )
    assert run.status == "queued" and run.queries == ["Coffee chemistry", "coffee safety"]
    assert search.get_run(
        db_session, run_id=run.id, organization_id=org_id, user_id=actor_id,
    ).id == run.id
    with pytest.raises(HTTPException) as denied:
        search.get_run(db_session, run_id=run.id, organization_id=uuid.uuid4(), user_id=actor_id)
    assert denied.value.status_code == 404
    with pytest.raises(HTTPException) as too_deep:
        search.create_run(
            db_session, organization_id=org_id, owner_user_id=actor_id, knowledge=knowledge, gap=None,
            mode="manual_update", supplied_queries=["query"], requested_depth=50_001,
            country="US", search_lang="en",
        )
    assert too_deep.value.status_code == 422
    with pytest.raises(HTTPException) as empty:
        search.create_run(
            db_session, organization_id=org_id, owner_user_id=actor_id, knowledge=knowledge, gap=None,
            mode="manual_update", supplied_queries=[" ", "\n"], requested_depth=1,
            country="US", search_lang="en",
        )
    assert empty.value.status_code == 422
    assert search.list_runs(
        db_session, organization_id=org_id, user_id=actor_id,
        knowledge_object_id=knowledge.id, gap_id=None, limit=10, offset=0,
    )["total"] == 1

    search.delete_credential(db_session, organization_id=org_id, actor_user_id=actor_id)
    assert search.credential_status(db_session, organization_id=org_id, can_configure=True)["configured"] is False
    search.delete_credential(db_session, organization_id=org_id, actor_user_id=actor_id)


def test_result_selection_import_rejects_bad_scheme_and_tracks_worker_failure(client, db_session, register_org):
    account, knowledge = _session(client, db_session, register_org)
    run = KnowledgeWebSearchRun(
        organization_id=knowledge.organization_id, owner_user_id=knowledge.owner_user_id,
        knowledge_object_id=knowledge.id, mode="manual_update", provider="brave", status="completed",
        queries=["coffee safety"], requested_depth=3, country="US", search_lang="en",
    )
    db_session.add(run)
    db_session.flush()
    results = []
    for position, url in enumerate(("file:///private/report", "https://docs.example.com/report.pdf",
                                    "https://docs.example.com/other"), start=1):
        row = KnowledgeWebSearchResult(
            organization_id=run.organization_id, run_id=run.id, url=url,
            normalized_url=search.normalize_url(url), url_hash=search.url_hash(url),
            domain=None, title=f"Result {position}", snippet=f"Snippet {position}",
            position=position, matched_queries=["coffee safety"], comparison_state="new",
        )
        db_session.add(row)
        results.append(row)
    db_session.flush()

    with pytest.raises(HTTPException) as invalid_ids:
        search.set_selection(
            db_session, run=run, result_ids=[uuid.uuid4()], selected=True,
            select_all=None, commit=False,
        )
    assert invalid_ids.value.status_code == 404
    with pytest.raises(HTTPException) as missing_state:
        search.set_selection(db_session, run=run, result_ids=[results[0].id], selected=None,
                             select_all=None, commit=False)
    assert missing_state.value.status_code == 422
    with pytest.raises(HTTPException) as conflicting_modes:
        search.set_selection(db_session, run=run, result_ids=[], selected=None,
                             select_all=True, select_top_n=1, commit=False)
    assert conflicting_modes.value.status_code == 422

    page = search.set_selection(
        db_session, run=run, result_ids=[], selected=None, select_all=None, select_top_n=2,
    )
    assert page["selected_count"] == 2
    outcome = search.import_selected(db_session, run=run, actor_user_id=knowledge.owner_user_id)
    assert outcome["attempted_count"] == 2 and outcome["queued_count"] == 1
    assert outcome["rejected_count"] == 1 and outcome["remaining_count"] == 0
    assert results[0].import_status == "rejected" and "Scheme" in results[0].import_error
    imported = results[1]
    assert imported.import_status == "queued" and imported.source_id is not None
    source = db_session.get(Source, imported.source_id)
    assert source.owner_user_id == knowledge.owner_user_id and source.url == "https://docs.example.com/report.pdf"
    job = db_session.get(SyncJob, imported.ingestion_job_id)
    assert job.payload["kind"] == "url" and job.payload["normalized_url"] == imported.url
    assert search.import_selected(db_session, run=run, actor_user_id=knowledge.owner_user_id)["queued_count"] == 0

    assert search.list_results(db_session, run=run, limit=10, offset=0)["total"] == 3
    job.status = SyncJobStatus.FAILED
    job.error_message = "temporary fetch failure"
    assert search.sync_import_status(db_session, job_id=job.id) == 1
    assert imported.import_status == "failed" and imported.import_error == "temporary fetch failure"
    search.mark_import_dispatch_failed(db_session, run=run, result_id=imported.id)
    assert imported.import_status == "failed" and "could not be queued" in imported.import_error
    assert search.mark_import_dispatch_failed(db_session, run=run, result_id=uuid.uuid4()) is None


def test_search_selection_rejects_invalid_top_n_and_preserves_url_identity(client, db_session, register_org):
    _account, knowledge = _session(client, db_session, register_org)
    run = KnowledgeWebSearchRun(
        organization_id=knowledge.organization_id, owner_user_id=knowledge.owner_user_id,
        knowledge_object_id=knowledge.id, mode="manual_update", provider="brave", status="completed",
        queries=["search"], requested_depth=1, country="US", search_lang="en",
    )
    db_session.add(run)
    db_session.flush()
    row = KnowledgeWebSearchResult(
        organization_id=run.organization_id, run_id=run.id,
        url="https://Example.com:443/paper?id=1#section", normalized_url=search.normalize_url(
            "https://Example.com:443/paper?id=1#section",
        ), url_hash=search.url_hash("https://Example.com:443/paper?id=1#section"),
        title="Paper", snippet="Has one result", position=1, matched_queries=["search"],
        comparison_state="new",
    )
    db_session.add(row)
    db_session.flush()
    assert row.normalized_url == "https://example.com/paper?id=1"
    with pytest.raises(HTTPException) as zero:
        search.set_selection(db_session, run=run, result_ids=[], selected=None,
                             select_all=None, select_top_n=0)
    assert zero.value.status_code == 422
    with pytest.raises(HTTPException) as too_many:
        search.set_selection(db_session, run=run, result_ids=[], selected=None,
                             select_all=None, select_top_n=2)
    assert too_many.value.status_code == 422
    selected = search.set_selection(
        db_session, run=run, result_ids=[row.id], selected=True, select_all=None,
    )
    assert selected["selected_count"] == 1 and row.selected is True


def _queued_run(db, knowledge, *, queries=None, depth=3, refresh_options=None):
    run = KnowledgeWebSearchRun(
        organization_id=knowledge.organization_id, owner_user_id=knowledge.owner_user_id,
        knowledge_object_id=knowledge.id, mode="manual_update", provider="brave", status="queued",
        queries=queries or ["source query"], requested_depth=depth, country="US", search_lang="en",
        refresh_options=refresh_options or {},
    )
    db.add(run)
    db.flush()
    return run


def _result(run, url, *, title, snippet, position=1):
    return KnowledgeWebSearchResult(
        organization_id=run.organization_id, run_id=run.id, url=url,
        normalized_url=search.normalize_url(url), url_hash=search.url_hash(url),
        domain="docs.example.com", title=title, snippet=snippet, position=position,
        matched_queries=["source query"], comparison_state="new",
    )


def test_execute_search_deduplicates_urls_and_records_comparison_counts(db_session, register_org, client, monkeypatch):
    _account, knowledge = _session(client, db_session, register_org)
    source_response = client.post("/api/v1/sources", headers=_account["headers"], json={
        "source_type": "website", "title": "Saved page", "url": "https://docs.example.com/saved",
    })
    assert source_response.status_code == 201, source_response.text
    previous = _queued_run(db_session, knowledge)
    previous.status = "completed"
    old_changed = _result(previous, "https://docs.example.com/changed", title="Old title", snippet="Old body")
    old_seen = _result(previous, "https://docs.example.com/seen", title="Stable", snippet="Stable body")
    db_session.add_all([old_changed, old_seen])
    db_session.flush()
    run = _queued_run(db_session, knowledge, queries=["first", "second"], depth=3)
    pages = {
        "first": [
            {"url": "https://docs.example.com/new", "title": "New", "snippet": "Unique facts", "position": 1},
            {"url": "https://docs.example.com/changed", "title": "Corrected", "snippet": "New body", "position": 2},
            {"url": "https://docs.example.com/seen", "title": "Stable", "snippet": "Stable body", "position": 3},
        ],
        "second": [
            {"url": "https://docs.example.com/new", "title": "New duplicate", "snippet": "Other excerpt",
             "position": 1, "page_age": "2026-01-01"},
            {"url": "https://docs.example.com/saved", "title": "Saved", "snippet": "Already owned", "position": 2},
        ],
    }

    class FakeSearchProvider:
        version, name, max_offset = "fixture-search-v1", "fixture", 9

        def __init__(self, _secret):
            pass

        def search(self, *, query, **_kwargs):
            return SimpleNamespace(items=pages[query], more_results_available=False)

    monkeypatch.setattr(search, "BraveSearchProvider", FakeSearchProvider)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_args: "simulated-provider-key")
    outcome = search.execute_run(db_session, run_id=run.id)
    db_session.refresh(run)
    assert outcome == {"status": "completed", "result_count": 4, "errors": 0}
    assert run.discovery_metadata["provider_version"] == "fixture-search-v1"
    assert run.discovery_metadata["discovery_complete"] is True
    assert run.new_result_count == 1 and run.changed_result_count == 1
    assert run.previously_seen_count == 1 and run.already_saved_count == 1
    items = db_session.scalars(select(KnowledgeWebSearchResult).where(
        KnowledgeWebSearchResult.run_id == run.id,
    )).all()
    new = next(row for row in items if row.url.endswith("/new"))
    assert len(items) == 4 and len(new.matched_queries) == 2
    assert new.page_age == "2026-01-01" and new.comparison_state == "new"


def test_execute_search_records_provider_cap_and_budget_exhaustion(db_session, register_org, client, monkeypatch):
    _account, knowledge = _session(client, db_session, register_org)

    class LimitedProvider:
        version, name, max_offset = "fixture-limited", "fixture", 0

        def __init__(self, _secret):
            self.calls = []

        def search(self, *, query, count, offset, **_kwargs):
            self.calls.append((query, count, offset))
            items = [{"url": f"https://limit.example/{i}", "title": str(i), "snippet": "body", "position": i + 1}
                     for i in range(count)]
            return SimpleNamespace(items=items, more_results_available=True)

    provider = LimitedProvider("fixture")
    monkeypatch.setattr(search, "BraveSearchProvider", lambda _secret: provider)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_args: "simulated-provider-key")
    capped = _queued_run(db_session, knowledge, depth=21)
    result = search.execute_run(db_session, run_id=capped.id)
    db_session.refresh(capped)
    assert result["status"] == "partial" and capped.error_kind == "provider_limit"
    assert capped.result_count == 20 and capped.discovery_metadata["complete_within_provider_limits"] is False
    assert capped.discovery_metadata["queries"][0]["maximum_offset"] == 0

    provider.calls.clear()
    budget = _queued_run(
        db_session, knowledge, queries=["first", "must-not-run"], depth=1,
        refresh_options={"max_provider_requests_per_run": 1},
    )
    result = search.execute_run(db_session, run_id=budget.id)
    db_session.refresh(budget)
    assert result["status"] == "partial" and budget.error_kind == "provider_request_budget"
    assert budget.refresh_options["provider_requests_used"] == 1
    assert [query for query, _, _ in provider.calls] == ["first"]


def test_execute_search_failures_are_durable_and_worker_claims_are_idempotent(
    db_session, register_org, client, monkeypatch,
):
    _account, knowledge = _session(client, db_session, register_org)
    run = _queued_run(db_session, knowledge)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_args: (_ for _ in ()).throw(
        HTTPException(status_code=503, detail="credential unavailable"),
    ))
    assert search.execute_run(db_session, run_id=run.id) == {
        "status": "failed", "reason": "credential_unavailable",
    }
    db_session.refresh(run)
    assert run.completed_at is not None and run.error_message == "credential unavailable"
    assert search.execute_run(db_session, run_id=run.id)["reason"] == "search session already completed"
    assert search.execute_run(db_session, run_id=uuid.uuid4())["reason"] == "search session not found"

    live = _queued_run(db_session, knowledge)
    live.status, live.started_at = "running", datetime.now(timezone.utc)
    db_session.flush()
    assert search.execute_run(db_session, run_id=live.id)["reason"] == "search session already has a worker"


def test_search_api_scopes_runs_manages_schedules_and_reports_dispatch_failures(
    client, db_session, register_org, monkeypatch,
):
    from app.workers import tasks

    account, knowledge = _session(client, db_session, register_org)
    base = "/api/v1/knowledge-web-search"
    headers = account["headers"]
    status = client.get(f"{base}/provider", headers=headers)
    assert status.status_code == 200 and status.json()["configured"] is True

    dispatched = []
    monkeypatch.setattr(tasks.execute_knowledge_web_search, "delay", lambda run_id: dispatched.append(run_id))
    created = client.post(f"{base}/runs", headers=headers, json={
        "knowledge_object_id": str(knowledge.id), "mode": "manual_update", "queries": ["Coffee safety"],
        "depth": 4, "country": "us", "search_lang": "EN",
    })
    assert created.status_code == 202, created.text
    run_id = uuid.UUID(created.json()["id"])
    assert dispatched == [str(run_id)]
    assert created.json()["country"] == "US" and created.json()["search_lang"] == "en"

    run_page = client.get(f"{base}/runs", headers=headers, params={
        "knowledge_object_id": str(knowledge.id), "limit": 1,
    })
    assert run_page.status_code == 200 and run_page.json()["total"] == 1
    assert run_page.json()["items"][0]["id"] == str(run_id)
    detail = client.get(f"{base}/runs/{run_id}", headers=headers)
    assert detail.status_code == 200 and detail.json()["queries"] == ["Coffee safety"]

    monkeypatch.setattr(tasks.execute_knowledge_web_search, "delay", lambda _run_id: (_ for _ in ()).throw(
        RuntimeError("simulated queue outage"),
    ))
    unqueued = client.post(f"{base}/runs", headers=headers, json={
        "knowledge_object_id": str(knowledge.id), "mode": "manual_update", "queries": ["Coffee storage"],
    })
    assert unqueued.status_code == 202
    assert unqueued.json()["status"] == "failed" and unqueued.json()["error_kind"] == "queue_unavailable"

    row = _result(db_session.get(KnowledgeWebSearchRun, run_id), "https://docs.example.com/new",
                  title="Fresh source", snippet="Complete source is fetched after selection")
    db_session.add(row)
    db_session.flush()
    results = client.get(f"{base}/runs/{run_id}/results", headers=headers, params={"limit": 1, "offset": 0})
    assert results.status_code == 200 and results.json()["items"][0]["id"] == str(row.id)
    invalid_modes = client.patch(f"{base}/runs/{run_id}/selection", headers=headers, json={
        "result_ids": [str(row.id)], "selected": True, "select_all": True,
    })
    assert invalid_modes.status_code == 422
    selected = client.patch(f"{base}/runs/{run_id}/selection", headers=headers, json={
        "result_ids": [str(row.id)], "selected": True,
    })
    assert selected.status_code == 200 and selected.json()["items"][0]["selected"] is True

    monkeypatch.setattr(tasks.ingest_document_job, "delay", lambda _job_id: (_ for _ in ()).throw(
        RuntimeError("simulated queue outage"),
    ))
    imported = client.post(f"{base}/runs/{run_id}/import", headers=headers)
    assert imported.status_code == 202, imported.text
    assert len(imported.json()["dispatch_errors"]) == 1
    db_session.refresh(row)
    assert row.import_status == "failed" and "could not be queued" in row.import_error

    missing_gap = client.post(f"{base}/runs", headers=headers, json={
        "knowledge_object_id": str(knowledge.id), "mode": "gap_auto", "queries": [],
    })
    assert missing_gap.status_code == 422
    other = register_org()
    isolated = client.get(f"{base}/runs/{run_id}", headers=other["headers"])
    assert isolated.status_code == 404

    schedule_path = f"{base}/schedules/{knowledge.id}"
    assert client.get(schedule_path, headers=headers).json() is None
    saved = client.put(schedule_path, headers=headers, json={
        "frequency": "weekly", "timezone": "UTC", "local_time": "03:00", "weekday": 2,
        "run_mode": "both", "depth": 5, "country": "us", "search_lang": "EN",
        "auto_process_authorized": False,
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["country"] == "US" and saved.json()["search_lang"] == "en"
    for action, expected in (("pause", "paused"), ("resume", "active"), ("cancel", "cancelled")):
        changed = client.post(f"{schedule_path}/{action}", headers=headers)
        assert changed.status_code == 200 and changed.json()["status"] == expected
    assert client.post(f"{base}/schedules/{uuid.uuid4()}/pause", headers=headers).status_code == 404


def test_search_run_validates_gap_ownership_mode_and_queries(
    client, db_session, register_org, monkeypatch,
):
    from app.workers import tasks

    account, knowledge = _session(client, db_session, register_org)
    headers = account["headers"]
    other_topic = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Tea chemistry", "object_type": "topic",
    })
    assert other_topic.status_code == 201, other_topic.text
    gap = client.post("/api/v1/knowledge-gaps", headers=headers, json={
        "knowledge_object_id": str(knowledge.id),
        "gap_type": "source_gap",
        "description": "Reliable measurements of caffeine extraction are missing.",
    })
    assert gap.status_code == 201, gap.text
    gap_id = gap.json()["id"]
    dispatched = []
    monkeypatch.setattr(tasks.execute_knowledge_web_search, "delay", dispatched.append)
    route = "/api/v1/knowledge-web-search/runs"
    for topic_id, mode, queries, status, message in (
        (other_topic.json()["id"], "gap_auto", [], 404, "Knowledge gap not found"),
        (str(knowledge.id), "manual_update", ["Caffeine"], 422,
         "Knowledge update searches cannot be attached to a gap"),
        (str(knowledge.id), "gap_manual", [], 422, "Enter at least one search query"),
    ):
        response = client.post(route, headers=headers, json={
            "knowledge_object_id": topic_id, "gap_id": gap_id, "mode": mode, "queries": queries,
        })
        assert response.status_code == status, response.text
        assert response.json()["error"]["message"] == message
    assert dispatched == []
    assert db_session.scalars(select(KnowledgeWebSearchRun).where(
        KnowledgeWebSearchRun.organization_id == knowledge.organization_id,
    )).all() == []

    queued = client.post(route, headers=headers, json={
        "knowledge_object_id": str(knowledge.id), "gap_id": gap_id,
        "mode": "gap_manual", "queries": ["Caffeine extraction measurements"],
    })
    assert queued.status_code == 202, queued.text
    assert queued.json()["gap_id"] == gap_id
    assert queued.json()["queries"] == ["Caffeine extraction measurements"]
    assert dispatched == [queued.json()["id"]]
    params = {"knowledge_object_id": str(knowledge.id), "gap_id": gap_id}
    listed = client.get(route, headers=headers, params=params)
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert [item["id"] for item in listed.json()["items"]] == dispatched
    isolated = client.get(route, headers=register_org()["headers"], params=params)
    assert isolated.status_code == 404, isolated.text


def test_search_provider_credentials_and_connection_test_never_expose_secret(
    client, db_session, register_org, monkeypatch,
):
    from app.models.audit_log import AuditLog
    import app.security.credential_crypto as credential_crypto
    import app.api.v1.knowledge_web_search as api

    account, _knowledge = _session(client, db_session, register_org)
    base = "/api/v1/knowledge-web-search/provider"
    monkeypatch.setattr(credential_crypto, "encrypt", lambda value: f"cipher::{value}")
    monkeypatch.setattr(credential_crypto, "decrypt", lambda value: value.removeprefix("cipher::"))
    saved = client.put(f"{base}/credential", headers=account["headers"], json={"secret": "owner-secret-token"})
    assert saved.status_code == 200 and saved.json()["configured"] is True
    assert saved.json()["credential_last4"] == "oken" and "owner-secret-token" not in saved.text

    class SimulatedProvider:
        def __init__(self, _secret):
            pass

        def search(self, **_kwargs):
            return SimpleNamespace(items=[{"url": "https://example.test/one"}])

    monkeypatch.setattr(api, "BraveSearchProvider", SimulatedProvider)
    connected = client.post(f"{base}/test", headers=account["headers"])
    assert connected.status_code == 200 and connected.json() == {"status": "connected", "sample_result_count": 1}
    audit = db_session.scalar(select(AuditLog).where(AuditLog.action == "knowledge_web_search.credential_tested"))
    assert audit is not None and audit.new_value["result_count"] == 1

    class UnavailableProvider(SimulatedProvider):
        def search(self, **_kwargs):
            raise api.BraveSearchError("provider unavailable", kind="unavailable")

    monkeypatch.setattr(api, "BraveSearchProvider", UnavailableProvider)
    failed = client.post(f"{base}/test", headers=account["headers"])
    assert failed.status_code == 200 and failed.json()["status"] == "failed"
    assert failed.json()["reason"] == "unavailable"
    removed = client.delete(f"{base}/credential", headers=account["headers"])
    assert removed.status_code == 204
    assert client.get(base, headers=account["headers"]).json()["configured"] is False


def test_scholarly_federation_is_run_scoped_and_preserves_results_on_partial_failure(
    client, db_session, register_org, monkeypatch,
):
    from app.integrations.research.scholarly import ProviderUnavailable, ScholarlyRecord
    from app.integrations.web_search import keyword_federation as federation

    account, knowledge = _session(client, db_session, register_org)
    options = dict(organization_id=knowledge.organization_id, owner_user_id=knowledge.owner_user_id,
                   knowledge=knowledge, gap=None, mode="manual_update", supplied_queries=["coffee"],
                   requested_depth=5, country="US", search_lang="en")
    original = db_session.scalar(select(KnowledgeWebSearchCredential).where(
        KnowledgeWebSearchCredential.organization_id == knowledge.organization_id))
    snapshot = (original.id, original.provider, original.credential_ciphertext)
    assert search.create_run(db_session, **options).provider == "brave"

    def matches(provider, query, limit):
        assert query == "coffee" and limit == 5
        return [ScholarlyRecord(provider.name, "shared", "Shared result", doi="10.1000/sample")]

    def unavailable(provider, query, limit):
        raise ProviderUnavailable("HTTP 503")

    monkeypatch.setattr(federation.CrossrefProvider, "search", matches)
    monkeypatch.setattr(federation.EuropePMCProvider, "search", matches)
    monkeypatch.setattr(federation.PubMedProvider, "search", unavailable)
    run = search.create_run(db_session, scholarly_federation=True, **options)
    assert run.provider == "scholarly_federation"
    result = search.execute_run(db_session, run_id=run.id)
    assert result["status"] == "partial"
    assert result["result_count"] == 1 and run.error_kind == "provider_unavailable"
    row = db_session.scalar(select(KnowledgeWebSearchResult).where(KnowledgeWebSearchResult.run_id == run.id))
    assert row.url == "https://doi.org/10.1000/sample"
    assert row.matched_queries[0]["providers"] == ["crossref", "europepmc"]
    db_session.refresh(original)
    assert (original.id, original.provider, original.credential_ciphertext) == snapshot


def test_scholarly_result_pages_reuse_query_and_preserve_rank(monkeypatch):
    from app.integrations.research.scholarly import ScholarlyRecord
    from app.integrations.web_search import keyword_federation as federation

    calls = []
    def records(provider, query, limit):
        calls.append((provider.name, query, limit))
        return [ScholarlyRecord(provider.name, str(i), f"Record {i}", doi=f"10.1000/{i}") for i in range(limit)]

    for catalog in (federation.CrossrefProvider, federation.PubMedProvider, federation.EuropePMCProvider):
        monkeypatch.setattr(catalog, "search", records)
    provider = federation.ScholarlyKeywordSearch(24)
    args = dict(query="coffee", count=20, country="US", search_lang="en")
    first = provider.search(**args, offset=0)
    second = provider.search(**args, offset=1)
    assert len(first.items) == 20 and first.more_results_available
    assert len(second.items) == 4 and not second.more_results_available
    assert second.items[0]["position"] == 1 and second.items[0]["url"].endswith("/20")
    assert len(calls) == 3


def test_stalled_search_resumes_with_bounded_deduplicated_expansion(
    db_session, register_org, client, monkeypatch,
):
    _, knowledge = _session(client, db_session, register_org)
    run = _queued_run(db_session, knowledge, queries=["coffee"], depth=3)
    initial_start = datetime.now(timezone.utc) - timedelta(hours=2)
    run.status, run.started_at = "running", initial_start
    run.refresh_options = {"query_expansion_limit": 3}
    db_session.flush()
    searched = []
    class Catalog:
        def suggest(self, **args):
            assert args["count"] == 3
            return ["COFFEE", "coffee roast", "coffee extraction"]
        def search(self, **args):
            searched.append(args["query"])
            return SimpleNamespace(items=[], more_results_available=False)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_: "fixture")
    monkeypatch.setattr(search, "BraveSearchProvider", lambda *_: Catalog())
    assert search.execute_run(db_session, run_id=run.id)["status"] == "completed"
    assert searched == ["coffee", "coffee roast", "coffee extraction"]
    assert run.started_at == initial_start and run.lease_at > initial_start
    assert run.refresh_options["expansion_completed"]
    assert search.execute_run(db_session, run_id=run.id)["status"] == "skipped"


def test_replaced_search_claim_cannot_publish_results(db_session, register_org, client, monkeypatch):
    _, knowledge = _session(client, db_session, register_org)
    run = _queued_run(db_session, knowledge, queries=["coffee"], depth=1)
    class Catalog:
        def search(self, **args):
            run.lease_at = run.lease_at + timedelta(seconds=1)
            db_session.commit()
            return SimpleNamespace(items=[{"url": "https://example.org/reference", "title": "Result"}],
                                   more_results_available=False)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_: "fixture")
    monkeypatch.setattr(search, "BraveSearchProvider", lambda *_: Catalog())
    result = search.execute_run(db_session, run_id=run.id)
    assert result == {"status": "skipped", "reason": "worker claim replaced"}
    assert not db_session.scalars(select(KnowledgeWebSearchResult).where(KnowledgeWebSearchResult.run_id == run.id)).all()
