"""Regression tests for ResearchProject updates through the real API fixtures."""

from fastapi.testclient import TestClient


def _create_project(client: TestClient, headers: dict) -> dict:
    response = client.post(
        "/api/v1/research/projects",
        json={
            "name": "Original name",
            "objective": "Original objective.",
            "mode": "exploratory",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_update_project_objective_only_preserves_name(client: TestClient, register_org) -> None:
    org = register_org()
    project = _create_project(client, org["headers"])

    response = client.patch(
        f"/api/v1/research/projects/{project['id']}",
        json={"objective": "Updated objective."},
        headers=org["headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Original name"
    assert body["objective"] == "Updated objective."


def test_update_project_name_only_preserves_objective(client: TestClient, register_org) -> None:
    org = register_org()
    project = _create_project(client, org["headers"])

    response = client.patch(
        f"/api/v1/research/projects/{project['id']}",
        json={"name": "Updated name"},
        headers=org["headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Updated name"
    assert body["objective"] == "Original objective."


def test_update_project_name_and_objective_together(client: TestClient, register_org) -> None:
    org = register_org()
    project = _create_project(client, org["headers"])

    response = client.patch(
        f"/api/v1/research/projects/{project['id']}",
        json={"name": "Updated name", "objective": "Updated objective."},
        headers=org["headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Updated name"
    assert body["objective"] == "Updated objective."
