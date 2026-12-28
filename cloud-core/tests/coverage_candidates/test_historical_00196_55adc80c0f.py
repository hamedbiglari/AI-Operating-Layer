"""Regression coverage for Coverage Audit history filtering."""
from fastapi.testclient import TestClient

from tests.test_knowledge_schema import _category, _topic

K = "/api/v1/knowledge"
C = "/api/v1/categories"
HISTORY = "/api/v1/coverage-audits"


def _run_topic_coverage(client: TestClient, org: dict, ko: dict) -> dict:
    response = client.post(f"{K}/{ko['id']}/coverage/run", headers=org["headers"])
    assert response.status_code == 201, response.text
    return response.json()


def _run_category_coverage(client: TestClient, org: dict, category: dict) -> dict:
    response = client.post(f"{C}/{category['id']}/coverage/run", headers=org["headers"])
    assert response.status_code == 201, response.text
    return response.json()


def _history(client: TestClient, org: dict, **params) -> dict:
    response = client.get(HISTORY, headers=org["headers"], params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_history_scope_filter_returns_only_matching_audits_and_org_isolation(
    client: TestClient, register_org
) -> None:
    org = register_org()
    other_org = register_org()

    category = _category(client, org)
    topic = _topic(client, org, "Scope filter topic", category["id"])
    topic_audit = _run_topic_coverage(client, org, topic)
    category_audit = _run_category_coverage(client, org, category)

    other_category = _category(client, other_org)
    other_topic = _topic(client, other_org, "Other org topic", other_category["id"])
    _run_topic_coverage(client, other_org, other_topic)

    all_page = _history(client, org)
    assert all_page["total"] == 2
    assert {item["status"] for item in all_page["items"]} == {"succeeded"}

    topic_page = _history(client, org, scope="topic")
    assert topic_page["total"] == 1
    assert len(topic_page["items"]) == 1
    assert topic_page["items"][0]["status"] == topic_audit["status"]

    category_page = _history(client, org, scope="category")
    assert category_page["total"] == 1
    assert len(category_page["items"]) == 1
    assert category_page["items"][0]["status"] == category_audit["status"]


def test_history_status_filter_excludes_nonmatching_audits(
    client: TestClient, register_org
) -> None:
    org = register_org()
    category = _category(client, org)
    topic = _topic(client, org, "Status filter topic", category["id"])
    _run_topic_coverage(client, org, topic)

    succeeded = _history(client, org, status="succeeded")
    assert succeeded["total"] == 1
    assert [item["status"] for item in succeeded["items"]] == ["succeeded"]

    failed = _history(client, org, status="failed")
    assert failed["total"] == 0
    assert failed["items"] == []


def test_history_category_filter_returns_only_requested_category(
    client: TestClient, register_org
) -> None:
    org = register_org()
    first_category = _category(client, org)
    second_category = _category(client, org)
    first_topic = _topic(client, org, "First category topic", first_category["id"])
    second_topic = _topic(client, org, "Second category topic", second_category["id"])

    first_audit = _run_category_coverage(client, org, first_category)
    _run_category_coverage(client, org, second_category)

    # Keep the topics referenced so both categories are non-empty fixtures.
    assert first_topic["id"] and second_topic["id"]

    filtered = _history(client, org, category_id=first_category["id"])
    assert filtered["total"] == 1
    assert len(filtered["items"]) == 1
    assert filtered["items"][0]["status"] == first_audit["status"]

    unfiltered = _history(client, org)
    assert unfiltered["total"] == 2
