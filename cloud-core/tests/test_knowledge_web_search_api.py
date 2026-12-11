"""API coverage for federated knowledge web search runs."""

from uuid import UUID

from app.models.knowledge_web_search import KnowledgeWebSearchRun


def _create_knowledge(client, headers, name="Saffron"):
    response = client.post(
        "/api/v1/knowledge",
        headers=headers,
        json={"canonical_name": name, "object_type": "ingredient"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _prevent_search_dispatch(monkeypatch):
    queued = []
    monkeypatch.setattr(
        "app.workers.tasks.execute_knowledge_web_search.delay",
        lambda run_id: queued.append(run_id),
    )
    return queued


def test_manual_search_run_normalizes_queries_and_deduplicates_providers(
    client, db_session, register_org, monkeypatch
):
    org = register_org()
    knowledge = _create_knowledge(client, org["headers"])
    queued = _prevent_search_dispatch(monkeypatch)

    response = client.post(
        "/api/v1/knowledge-web-search/runs",
        headers=org["headers"],
        json={
            "knowledge_object_id": knowledge["id"],
            "mode": "manual_update",
            "queries": [
                " saffron   health ",
                "SAFFRON health",
                "saffron\ngrowing conditions",
            ],
            "depth": 40,
            "query_expansion_limit": 0,
            "country": "ir",
            "search_lang": "fa-IR",
            "selected_providers": ["crossref", "exa", "crossref"],
        },
    )

    assert response.status_code == 202, response.text
    run = response.json()
    assert run["status"] == "queued"
    assert run["queries"] == ["saffron health", "saffron growing conditions"]
    assert run["query_count"] == 2
    assert run["selected_providers"] == ["crossref", "exa"]
    assert run["country"] == "IR"
    assert run["search_lang"] == "fa-ir"
    assert queued == [run["id"]]

    persisted = db_session.get(KnowledgeWebSearchRun, UUID(run["id"]))
    assert persisted is not None
    assert persisted.owner_user_id == UUID(org["user"]["id"])


def test_saved_keyword_search_uses_imported_keyword_rows(client, register_org, monkeypatch):
    org = register_org()
    knowledge = _create_knowledge(client, org["headers"])
    keywords_url = f"/api/v1/knowledge/{knowledge['id']}/keywords"
    added = client.post(
        keywords_url,
        headers=org["headers"],
        json=[
            {"keyword": "saffron benefits"},
            {"keyword": "saffron cultivation"},
        ],
    )
    assert added.status_code == 201, added.text
    queued = _prevent_search_dispatch(monkeypatch)

    response = client.post(
        "/api/v1/knowledge-web-search/runs",
        headers=org["headers"],
        json={
            "knowledge_object_id": knowledge["id"],
            "mode": "saved_keywords",
            "query_expansion_limit": 0,
            "selected_providers": ["crossref"],
        },
    )

    assert response.status_code == 202, response.text
    run = response.json()
    assert run["queries"] == ["saffron benefits", "saffron cultivation"]
    assert queued == [run["id"]]


def test_search_run_rejects_unknown_provider_without_creating_a_run(
    client, db_session, register_org, monkeypatch
):
    org = register_org()
    knowledge = _create_knowledge(client, org["headers"])
    queued = _prevent_search_dispatch(monkeypatch)

    response = client.post(
        "/api/v1/knowledge-web-search/runs",
        headers=org["headers"],
        json={
            "knowledge_object_id": knowledge["id"],
            "mode": "manual_update",
            "queries": ["saffron benefits"],
            "query_expansion_limit": 0,
            "selected_providers": ["not-a-provider"],
        },
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert "Unsupported search provider" in error["message"]
    assert queued == []
    assert db_session.query(KnowledgeWebSearchRun).count() == 0


def test_search_run_is_not_visible_to_another_organization(
    client, register_org, monkeypatch
):
    owner = register_org()
    knowledge = _create_knowledge(client, owner["headers"])
    queued = _prevent_search_dispatch(monkeypatch)

    created = client.post(
        "/api/v1/knowledge-web-search/runs",
        headers=owner["headers"],
        json={
            "knowledge_object_id": knowledge["id"],
            "mode": "manual_update",
            "queries": ["saffron benefits"],
            "query_expansion_limit": 0,
            "selected_providers": ["crossref"],
        },
    )
    assert created.status_code == 202, created.text
    assert queued == [created.json()["id"]]

    other_org = register_org()
    response = client.get(
        f"/api/v1/knowledge-web-search/runs/{created.json()['id']}",
        headers=other_org["headers"],
    )

    assert response.status_code == 404
