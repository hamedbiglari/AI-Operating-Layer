import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.models.enums import IntentType
from app.services import intent_classifier


def _import_one(client: TestClient, headers: dict, text: str) -> dict:
    response = client.post(
        "/api/v1/queries/import",
        data={"source": "manual", "rows_json": json.dumps([{"query": text}])},
        headers=headers,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["items"][0]


def _classify(client: TestClient, headers: dict, query_id: str) -> list[dict]:
    response = client.post(f"/api/v1/queries/{query_id}/classify", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_classify_skips_primary_assignment_when_query_already_has_primary(
    client: TestClient, register_org
) -> None:
    org = register_org()
    query = _import_one(client, org["headers"], "قیمت ترنجبین")

    manual = client.post(
        f"/api/v1/queries/{query['query_id']}/intents",
        json={"intent_type": "information", "is_primary": True},
        headers=org["headers"],
    )
    assert manual.status_code == 201, manual.text

    created = _classify(client, org["headers"], query["query_id"])
    assert any(intent["intent_type"] == "price" for intent in created)
    assert all(intent["is_primary"] is False for intent in created)

    all_intents = client.get(
        f"/api/v1/queries/{query['query_id']}/intents", headers=org["headers"]
    ).json()["items"]
    primaries = [intent for intent in all_intents if intent["is_primary"]]
    assert len(primaries) == 1
    assert primaries[0]["intent_type"] == "information"

    refreshed = client.get(
        f"/api/v1/queries/{query['query_id']}", headers=org["headers"]
    ).json()
    assert refreshed["status"] == "classified"


def test_classify_leaves_no_primary_when_pick_primary_returns_none(
    client: TestClient, register_org, monkeypatch
) -> None:
    org = register_org()
    query = _import_one(client, org["headers"], "قیمت ترنجبین")

    monkeypatch.setattr(intent_classifier, "pick_primary", lambda matches: None)

    created = _classify(client, org["headers"], query["query_id"])
    assert created
    assert all(intent["is_primary"] is False for intent in created)

    refreshed = client.get(
        f"/api/v1/queries/{query['query_id']}", headers=org["headers"]
    ).json()
    assert refreshed["status"] == "classified"


def test_classify_scans_created_intents_to_assign_selected_primary(
    client: TestClient, register_org, monkeypatch
) -> None:
    text = "قیمت ترنجبین اصل کجا بخریم"
    matches = intent_classifier.classify(text)
    assert len(matches) >= 2
    expected_primary_type = matches[-1].intent_type.value

    monkeypatch.setattr(
        intent_classifier,
        "pick_primary",
        lambda rule_matches: rule_matches[-1] if rule_matches else None,
    )

    org = register_org()
    query = _import_one(client, org["headers"], text)

    created = _classify(client, org["headers"], query["query_id"])
    assert len(created) == len(matches)
    primaries = [intent for intent in created if intent["is_primary"]]
    assert len(primaries) == 1
    assert primaries[0]["intent_type"] == expected_primary_type
    assert created[0]["is_primary"] is False


def test_classify_does_not_assign_primary_when_selected_match_was_not_created(
    client: TestClient, register_org, monkeypatch
) -> None:
    org = register_org()
    query = _import_one(client, org["headers"], "قیمت ترنجبین")

    monkeypatch.setattr(
        intent_classifier,
        "pick_primary",
        lambda matches: SimpleNamespace(intent_type=IntentType.ORIGIN),
    )

    created = _classify(client, org["headers"], query["query_id"])
    assert created
    assert all(intent["is_primary"] is False for intent in created)


def test_classify_does_not_revert_archived_query_status(
    client: TestClient, register_org
) -> None:
    org = register_org()
    query = _import_one(client, org["headers"], "قیمت ترنجبین")

    archive = client.post(
        f"/api/v1/queries/{query['query_id']}/archive", headers=org["headers"]
    )
    assert archive.status_code < 400, archive.text

    created = _classify(client, org["headers"], query["query_id"])
    assert any(intent["intent_type"] == "price" for intent in created)

    refreshed = client.get(
        f"/api/v1/queries/{query['query_id']}", headers=org["headers"]
    ).json()
    assert refreshed["status"] == "archived"
