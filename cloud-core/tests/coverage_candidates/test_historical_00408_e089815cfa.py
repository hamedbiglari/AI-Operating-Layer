"""Regression tests for ResearchProject listing filters and tenant scope."""

import uuid

from app.services.research_project_service import list_research_projects


def _create_knowledge_object(client, headers: dict) -> dict:
    response = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": f"Taranjabin-{uuid.uuid4()}", "object_type": "plant"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_gap(client, headers: dict) -> dict:
    knowledge_object = _create_knowledge_object(client, headers)
    response = client.post(
        "/api/v1/knowledge-gaps",
        json={
            "knowledge_object_id": knowledge_object["id"],
            "gap_type": "evidence_gap",
            "description": "Missing evidence.",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_project(
    client,
    headers: dict,
    *,
    name: str,
    mode: str = "exploratory",
    knowledge_gap_id: str | None = None,
) -> dict:
    payload = {"name": name, "objective": "Test objective.", "mode": mode}
    if knowledge_gap_id is not None:
        payload["knowledge_gap_id"] = knowledge_gap_id

    response = client.post("/api/v1/research/projects", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_list_research_projects_filters_by_knowledge_gap_without_user_scope(
    client, register_org, db_session
) -> None:
    org = register_org()
    other_org = register_org()
    gap = _create_gap(client, org["headers"])

    matching_project = _create_project(
        client,
        org["headers"],
        name="Gap-driven project",
        mode="gap_driven",
        knowledge_gap_id=gap["id"],
    )
    _create_project(client, org["headers"], name="Unrelated exploratory project")
    _create_project(client, other_org["headers"], name="Other organization project")

    organization_id = uuid.UUID(org["organization"]["id"])
    knowledge_gap_id = uuid.UUID(gap["id"])

    projects, total = list_research_projects(
        db_session,
        organization_id=organization_id,
        user_id=None,
        knowledge_gap_id=knowledge_gap_id,
        limit=10,
        offset=0,
    )

    assert total == 1
    assert len(projects) == 1
    assert projects[0].id == uuid.UUID(matching_project["id"])
    assert projects[0].organization_id == organization_id
    assert projects[0].knowledge_gap_id == knowledge_gap_id


def test_list_research_projects_applies_user_readability_scope(
    client, register_org, db_session
) -> None:
    org = register_org()
    project = _create_project(client, org["headers"], name="Readable project")

    organization_id = uuid.UUID(org["organization"]["id"])
    user_id = uuid.UUID(org["user"]["id"])

    projects, total = list_research_projects(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        limit=10,
        offset=0,
    )

    assert total == 1
    assert [item.id for item in projects] == [uuid.UUID(project["id"])]
    assert all(item.organization_id == organization_id for item in projects)
