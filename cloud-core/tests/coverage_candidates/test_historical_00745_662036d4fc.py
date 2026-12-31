"""Regression tests for organization update behavior (V2-TASK-00745)."""

from fastapi.testclient import TestClient


def _organization_name(org: dict) -> str:
    return org["organization"]["name"]


def test_update_organization_with_null_name_preserves_existing_name(
    client: TestClient, register_org
) -> None:
    org = register_org()
    original_name = _organization_name(org)

    response = client.patch(
        "/api/v1/organizations/me",
        json={"name": None},
        headers=org["headers"],
    )

    assert response.status_code == 200
    assert response.json()["id"] == org["organization"]["id"]
    assert response.json()["name"] == original_name

    persisted = client.get("/api/v1/organizations/me", headers=org["headers"])
    assert persisted.status_code == 200
    assert persisted.json()["name"] == original_name


def test_update_organization_with_name_persists_new_name(
    client: TestClient, register_org
) -> None:
    org = register_org()
    new_name = "Renamed Org 00745"

    response = client.patch(
        "/api/v1/organizations/me",
        json={"name": new_name},
        headers=org["headers"],
    )

    assert response.status_code == 200
    assert response.json()["id"] == org["organization"]["id"]
    assert response.json()["name"] == new_name

    persisted = client.get("/api/v1/organizations/me", headers=org["headers"])
    assert persisted.status_code == 200
    assert persisted.json()["name"] == new_name
