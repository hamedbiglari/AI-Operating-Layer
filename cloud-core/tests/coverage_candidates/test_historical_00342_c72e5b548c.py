"""Regression tests for query_group_service.list_query_groups filter branches."""

from fastapi.testclient import TestClient


def _create_group(
    client: TestClient,
    headers: dict,
    *,
    name: str,
    primary_intent: str,
    priority: str | None = None,
) -> dict:
    payload = {"name": name, "primary_intent": primary_intent}
    if priority is not None:
        payload["priority"] = priority

    response = client.post("/api/v1/query-groups", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _list_groups(client: TestClient, headers: dict, **params) -> dict:
    response = client.get("/api/v1/query-groups", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_list_query_groups_without_filters_returns_all_org_groups(
    client: TestClient,
    register_org,
) -> None:
    org = register_org()
    _create_group(
        client,
        org["headers"],
        name="Price high",
        primary_intent="price",
        priority="high",
    )
    _create_group(
        client,
        org["headers"],
        name="Authenticity low",
        primary_intent="authenticity",
        priority="low",
    )

    body = _list_groups(client, org["headers"])

    assert body["total"] == 2
    assert {item["name"] for item in body["items"]} == {
        "Price high",
        "Authenticity low",
    }


def test_list_query_groups_filters_by_primary_intent(
    client: TestClient,
    register_org,
) -> None:
    org = register_org()
    _create_group(
        client,
        org["headers"],
        name="Price high",
        primary_intent="price",
        priority="high",
    )
    _create_group(
        client,
        org["headers"],
        name="Authenticity high",
        primary_intent="authenticity",
        priority="high",
    )

    body = _list_groups(client, org["headers"], primary_intent="price")

    assert body["total"] == 1
    assert [item["name"] for item in body["items"]] == ["Price high"]


def test_list_query_groups_filters_by_priority(
    client: TestClient,
    register_org,
) -> None:
    org = register_org()
    _create_group(
        client,
        org["headers"],
        name="Price high",
        primary_intent="price",
        priority="high",
    )
    _create_group(
        client,
        org["headers"],
        name="Price low",
        primary_intent="price",
        priority="low",
    )

    body = _list_groups(client, org["headers"], priority="high")

    assert body["total"] == 1
    assert [item["name"] for item in body["items"]] == ["Price high"]


def test_list_query_groups_filters_by_primary_intent_and_priority(
    client: TestClient,
    register_org,
) -> None:
    org = register_org()
    _create_group(
        client,
        org["headers"],
        name="Price high",
        primary_intent="price",
        priority="high",
    )
    _create_group(
        client,
        org["headers"],
        name="Price low",
        primary_intent="price",
        priority="low",
    )
    _create_group(
        client,
        org["headers"],
        name="Authenticity high",
        primary_intent="authenticity",
        priority="high",
    )

    body = _list_groups(
        client,
        org["headers"],
        primary_intent="price",
        priority="high",
    )

    assert body["total"] == 1
    assert [item["name"] for item in body["items"]] == ["Price high"]
