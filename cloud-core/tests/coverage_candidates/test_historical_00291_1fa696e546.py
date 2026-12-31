"""Regression tests for GET /visibility/projects/{project_id}/competitors."""

import uuid

from fastapi.testclient import TestClient


def _project(client: TestClient, headers: dict, **overrides) -> dict:
    payload = {
        "name": f"proj-{uuid.uuid4().hex[:8]}",
        "markets": ["US"],
        "languages": ["en"],
        "platforms": ["chatgpt"],
        "target_brand": "Taranjabin Co",
        "target_domain": "merchant.example",
    }
    payload.update(overrides)
    response = client.post("/api/v1/visibility/projects", json=payload, headers=headers)
    assert response.status_code in (200, 201)
    return response.json()


def _competitor(client: TestClient, headers: dict, project_id: str, name: str) -> dict:
    response = client.post(
        f"/api/v1/visibility/projects/{project_id}/competitors",
        json={"name": name, "domain": f"{name}.example"},
        headers=headers,
    )
    assert response.status_code in (200, 201)
    return response.json()


def test_list_competitors_returns_empty_page_for_new_project(
    client: TestClient, register_org
) -> None:
    org = register_org()
    project = _project(client, org["headers"])

    response = client.get(
        f"/api/v1/visibility/projects/{project['id']}/competitors",
        headers=org["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["total"] == 0
    assert isinstance(body["limit"], int)
    assert body["offset"] == 0


def test_list_competitors_paginates_and_sorts_project_rows(
    client: TestClient, register_org
) -> None:
    org = register_org()
    project = _project(client, org["headers"])

    for name in ("zulu", "alpha", "mike"):
        _competitor(client, org["headers"], project["id"], name)

    response = client.get(
        f"/api/v1/visibility/projects/{project['id']}/competitors"
        "?sort_by=name&sort_dir=asc&limit=2&offset=1",
        headers=org["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 2
    assert body["offset"] == 1
    assert [item["name"] for item in body["items"]] == ["mike", "zulu"]


def test_list_competitors_is_scoped_to_project_and_tenant(
    client: TestClient, register_org
) -> None:
    org_a, org_b = register_org(), register_org()
    project_a = _project(client, org_a["headers"])
    project_b = _project(client, org_b["headers"])

    _competitor(client, org_a["headers"], project_a["id"], "alpha-a")
    _competitor(client, org_b["headers"], project_b["id"], "alpha-b")

    list_a = client.get(
        f"/api/v1/visibility/projects/{project_a['id']}/competitors",
        headers=org_a["headers"],
    )
    list_b = client.get(
        f"/api/v1/visibility/projects/{project_b['id']}/competitors",
        headers=org_b["headers"],
    )

    assert list_a.status_code == 200
    assert list_b.status_code == 200
    assert list_a.json()["total"] == 1
    assert list_b.json()["total"] == 1
    assert [item["name"] for item in list_a.json()["items"]] == ["alpha-a"]
    assert [item["name"] for item in list_b.json()["items"]] == ["alpha-b"]

    cross_tenant = client.get(
        f"/api/v1/visibility/projects/{project_a['id']}/competitors",
        headers=org_b["headers"],
    )
    assert cross_tenant.status_code == 404


def test_list_competitors_returns_404_for_unknown_project(
    client: TestClient, register_org
) -> None:
    org = register_org()

    response = client.get(
        f"/api/v1/visibility/projects/{uuid.uuid4()}/competitors",
        headers=org["headers"],
    )

    assert response.status_code == 404
