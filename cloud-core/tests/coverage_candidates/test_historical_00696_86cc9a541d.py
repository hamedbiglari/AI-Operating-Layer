"""Regression tests for importing selected web-search results."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import KnowledgeWebSearchRun
from app.services import knowledge_web_search_service as search


def _make_run(client, db_session, register_org):
    account = register_org()
    response = client.post(
        "/api/v1/knowledge",
        headers=account["headers"],
        json={
            "canonical_name": f"Coffee chemistry {uuid.uuid4().hex}",
            "object_type": "topic",
        },
    )
    assert response.status_code == 201, response.text
    knowledge = db_session.get(KnowledgeObject, uuid.UUID(response.json()["id"]))
    run = KnowledgeWebSearchRun(
        organization_id=knowledge.organization_id,
        owner_user_id=knowledge.owner_user_id,
        knowledge_object_id=knowledge.id,
        mode="manual_update",
        provider="brave",
        status="completed",
        queries=["coffee safety"],
        requested_depth=3,
        country="US",
        search_lang="en",
    )
    db_session.add(run)
    db_session.flush()
    return account, knowledge, run


def test_import_selected_results_without_items_does_not_dispatch(
    client, db_session, register_org, monkeypatch
):
    account, _knowledge, run = _make_run(client, db_session, register_org)
    outcome = {"items": [], "imported": 0}
    dispatched = []
    marked = []

    import app.workers.tasks as tasks

    monkeypatch.setattr(
        tasks,
        "ingest_document_job",
        SimpleNamespace(delay=lambda job_id: dispatched.append(job_id)),
    )
    monkeypatch.setattr(
        search,
        "import_selected",
        lambda db, *, run, actor_user_id: outcome,
    )
    monkeypatch.setattr(
        search,
        "mark_import_dispatch_failed",
        lambda *args, **kwargs: marked.append((args, kwargs)),
    )

    response = client.post(
        f"/api/v1/knowledge-web-search/runs/{run.id}/import",
        headers=account["headers"],
    )

    assert response.status_code == 202, response.text
    assert response.json() == outcome
    assert dispatched == []
    assert marked == []


def test_import_selected_results_dispatches_and_marks_only_failed_enqueues(
    client, db_session, register_org, monkeypatch
):
    account, knowledge, run = _make_run(client, db_session, register_org)
    result_ids = [uuid.uuid4() for _ in range(3)]
    outcome = {
        "items": [
            {"job_id": "job-1", "result_id": str(result_ids[0])},
            {"job_id": "job-2", "result_id": str(result_ids[1])},
            {"job_id": "job-3", "result_id": str(result_ids[2])},
        ],
        "imported": 3,
    }
    dispatched = []
    marked = []
    import_calls = []

    import app.workers.tasks as tasks

    def fake_delay(job_id):
        dispatched.append(job_id)
        if job_id == "job-2":
            raise RuntimeError("broker unavailable")

    def fake_import(db, *, run, actor_user_id):
        import_calls.append((run.id, actor_user_id))
        return outcome

    def fake_mark_dispatch_failed(db, *, run, result_id):
        marked.append((run.id, result_id))

    monkeypatch.setattr(
        tasks,
        "ingest_document_job",
        SimpleNamespace(delay=fake_delay),
    )
    monkeypatch.setattr(search, "import_selected", fake_import)
    monkeypatch.setattr(search, "mark_import_dispatch_failed", fake_mark_dispatch_failed)

    response = client.post(
        f"/api/v1/knowledge-web-search/runs/{run.id}/import",
        headers=account["headers"],
    )

    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["items"] == outcome["items"]
    assert payload["dispatch_errors"] == ["job-2"]
    assert dispatched == ["job-1", "job-2", "job-3"]
    assert import_calls == [(run.id, knowledge.owner_user_id)]
    assert marked == [(run.id, result_ids[1])]
