"""Regression tests for ResearchTask updates while PENDING."""

from uuid import UUID

from fastapi.testclient import TestClient

from app.models.enums import ResearchTaskStatus
from app.models.research_task import ResearchTask
from app.services.research_task_service import update_research_task


def _create_pending_task(client: TestClient, headers: dict) -> tuple[dict, dict]:
    project = client.post(
        "/api/v1/research/projects",
        json={"name": "Update regression project", "objective": "x", "mode": "exploratory"},
        headers=headers,
    ).json()
    task = client.post(
        "/api/v1/research/tasks",
        json={
            "research_project_id": project["id"],
            "task_type": "web_search",
            "query": "original query",
        },
        headers=headers,
    ).json()
    return project, task


def test_update_pending_task_task_type_only_preserves_query(
    client: TestClient,
    register_org,
    db_session,
) -> None:
    org = register_org()
    _, task_body = _create_pending_task(client, org["headers"])
    task = db_session.get(ResearchTask, UUID(task_body["id"]))

    updated = update_research_task(
        db_session,
        task=task,
        task_type="literature_review",
        query=None,
        actor_user_id=UUID(org["user"]["id"]),
    )

    assert updated.task_type == "literature_review"
    assert updated.query == "original query"
    assert updated.status == ResearchTaskStatus.PENDING

    db_session.expire_all()
    persisted = db_session.get(ResearchTask, UUID(task_body["id"]))
    assert persisted.task_type == "literature_review"
    assert persisted.query == "original query"


def test_update_pending_task_query_only_preserves_task_type(
    client: TestClient,
    register_org,
    db_session,
) -> None:
    org = register_org()
    _, task_body = _create_pending_task(client, org["headers"])
    task = db_session.get(ResearchTask, UUID(task_body["id"]))

    updated = update_research_task(
        db_session,
        task=task,
        task_type=None,
        query="revised query",
        actor_user_id=UUID(org["user"]["id"]),
    )

    assert updated.task_type == "web_search"
    assert updated.query == "revised query"
    assert updated.status == ResearchTaskStatus.PENDING

    db_session.expire_all()
    persisted = db_session.get(ResearchTask, UUID(task_body["id"]))
    assert persisted.task_type == "web_search"
    assert persisted.query == "revised query"
