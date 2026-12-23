from app.models.knowledge_web_search import KnowledgeWebSearchRun, KnowledgeWebSearchResult
from app.services import knowledge_web_search_service as search
from uuid import UUID


class _Pages:
    name = "fixture"
    version = "controlled-fixture-v1"

    def __init__(self, _token, *, max_offset, more_at_limit=False):
        self.max_offset = max_offset
        self.more_at_limit = more_at_limit
        self.calls = []

    def search(self, *, query, country, search_lang, count, offset):
        from app.integrations.web_search.brave import BraveSearchPage

        self.calls.append((query, country, search_lang, count, offset))
        items = []
        for index in range(20):
            number = offset * 20 + index + 1
            items.append({
                "url": f"https://fixture.example/document/{number}",
                "title": f"Document {number}",
                "snippet": "Unique finding for document 1979" if number == 1979 else (
                    "Unique finding for document 2020" if number == 2020 else f"Fixture page {number}"
                ),
                "page_age": "2026-12-15",
                "position": index + 1,
            })
        return BraveSearchPage(items=items, more_results_available=(offset < self.max_offset or
                                                                    self.more_at_limit and offset == self.max_offset))


def _make_run(client, register_org, db_session, *, depth):
    account = register_org()
    response = client.post("/api/v1/knowledge", headers=account["headers"],
                           json={"canonical_name": "برنج", "object_type": "ingredient"})
    assert response.status_code == 201
    run = KnowledgeWebSearchRun(
        organization_id=UUID(account["organization"]["id"]), owner_user_id=UUID(account["user"]["id"]),
        knowledge_object_id=UUID(response.json()["id"]), mode="manual_update", provider="fixture",
        status="queued", queries=["every result"], requested_depth=depth,
        country="US", search_lang="fa",
    )
    db_session.add(run)
    db_session.commit()
    return run


def test_101_pages_retain_all_2020_ranked_results_including_tail(monkeypatch, client, register_org, db_session):
    run = _make_run(client, register_org, db_session, depth=2020)
    provider = _Pages("fixture", max_offset=100)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_: "fixture")
    monkeypatch.setattr(search, "BraveSearchProvider", lambda *_: provider)

    result = search.execute_run(db_session, run_id=run.id)

    rows = db_session.query(KnowledgeWebSearchResult).filter_by(run_id=run.id).all()
    assert result["status"] == "completed"
    assert len(provider.calls) == 101
    assert len(rows) == run.result_count == 2020
    by_url = {row.url: row for row in rows}
    assert "Unique finding for document 1979" in by_url["https://fixture.example/document/1979"].snippet
    assert "Unique finding for document 2020" in by_url["https://fixture.example/document/2020"].snippet
    assert run.discovery_metadata["complete_within_provider_limits"] is True
    assert run.discovery_metadata["queries"][0]["pages_retrieved"] == 101
    assert run.discovery_metadata["queries"][0]["search_language"] == "fa"


def test_provider_window_is_reported_as_partial_not_complete(monkeypatch, client, register_org, db_session):
    run = _make_run(client, register_org, db_session, depth=2020)
    provider = _Pages("fixture", max_offset=9, more_at_limit=True)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_: "fixture")
    monkeypatch.setattr(search, "BraveSearchProvider", lambda *_: provider)

    result = search.execute_run(db_session, run_id=run.id)

    assert result["status"] == "partial"
    assert run.result_count == 200
    assert run.discovery_metadata["complete_within_provider_limits"] is False
    assert "offsets 0-9" in run.discovery_metadata["limitations"][0]


def test_scheduled_provider_request_budget_reserves_before_external_call(
    monkeypatch, client, register_org, db_session,
):
    run = _make_run(client, register_org, db_session, depth=2020)
    run.refresh_options = {"max_provider_requests_per_run": 1}
    db_session.commit()
    provider = _Pages("fixture", max_offset=100)
    monkeypatch.setattr(search, "_decrypt_provider_key", lambda *_: "fixture")
    monkeypatch.setattr(search, "BraveSearchProvider", lambda *_: provider)

    result = search.execute_run(db_session, run_id=run.id)

    assert result["status"] == "partial"
    assert len(provider.calls) == 1
    assert run.refresh_options["provider_requests_used"] == 1
    assert run.discovery_metadata["provider_request_budget"] == 1
    assert run.discovery_metadata["discovery_complete"] is False
    assert run.discovery_metadata["limitations"] == ["Scheduled provider request budget was reached."]
