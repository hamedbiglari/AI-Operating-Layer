"""Database regressions for the knowledge keyword listing endpoint."""

from uuid import UUID, uuid4

import pytest

from app.models.ai_center import KnowledgeKeyword
from app.models.enums import ResearchMode
from app.models.research_project import ResearchProject
from app.models.research_task import ResearchTask


def _create_knowledge_object(client, org, name):
    response = client.post(
        "/api/v1/knowledge",
        headers=org["headers"],
        json={"canonical_name": name, "object_type": "ingredient"},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


@pytest.fixture
def keyword_workspace(client, register_org):
    org = register_org()
    object_id = _create_knowledge_object(client, org, "Keyword listing topic")
    return org, object_id, f"/api/v1/knowledge/{object_id}/keywords"


def test_list_keywords_filters_by_kind_before_paginating(client, db_session, keyword_workspace):
    org, object_id, url = keyword_workspace
    organization_id = UUID(org["organization"]["id"])
    other_object_id = _create_knowledge_object(client, org, "Separate keyword topic")
    db_session.add_all(
        KnowledgeKeyword(
            organization_id=organization_id,
            knowledge_object_id=knowledge_id,
            keyword=keyword,
            normalized=keyword,
            kind=kind,
            volume=volume,
        )
        for knowledge_id, keyword, kind, volume in (
            (object_id, "alpha", "question", 10),
            (object_id, "beta", "question", 20),
            (object_id, "gamma", "primary", 30),
            (other_object_id, "delta", "question", 40),
        )
    )
    db_session.flush()

    unfiltered = client.get(url, headers=org["headers"], params={"sort_by": "volume", "sort_dir": "desc"})
    assert unfiltered.status_code == 200, unfiltered.text
    assert unfiltered.json()["total"] == 3
    assert [item["keyword"] for item in unfiltered.json()["items"]] == ["gamma", "beta", "alpha"]

    filtered = client.get(
        url,
        headers=org["headers"],
        params={"kind": "question", "sort_by": "volume", "sort_dir": "desc", "limit": 1, "offset": 1},
    )
    assert filtered.status_code == 200, filtered.text
    page = filtered.json()
    assert (page["total"], page["limit"], page["offset"]) == (2, 1, 1)
    assert [(item["keyword"], item["kind"]) for item in page["items"]] == [("alpha", "question")]


def _create_research_task(db_session, org, privacy_state):
    organization_id = UUID(org["organization"]["id"])
    project = ResearchProject(
        organization_id=organization_id,
        name=f"{privacy_state} keyword research",
        objective="Seed provenance for keyword listing",
        mode=ResearchMode.USER_DRIVEN,
        privacy_state=privacy_state,
        owner_user_id=UUID(org["user"]["id"]) if privacy_state == "private" else None,
    )
    task = ResearchTask(
        organization_id=organization_id,
        research_project=project,
        task_type="manual_entry",
        query="Keyword provenance fixture",
    )
    db_session.add(task)
    db_session.flush()
    return str(task.id)


def test_list_keywords_ignores_malformed_provenance_and_returns_only_shared_local_tasks(
    client, db_session, register_org, keyword_workspace
):
    org, object_id, url = keyword_workspace
    other_org = register_org()
    shared_task_id = _create_research_task(db_session, org, "shared")
    private_task_id = _create_research_task(db_session, org, "private")
    foreign_task_id = _create_research_task(db_session, other_org, "shared")
    stored_references = ["legacy-invalid-id", private_task_id, foreign_task_id, str(uuid4()), shared_task_id]
    keyword = KnowledgeKeyword(
        organization_id=UUID(org["organization"]["id"]),
        knowledge_object_id=object_id,
        keyword="provenance example",
        normalized="provenance example",
        kind="primary",
        research_task_ids=stored_references,
    )
    db_session.add(keyword)
    db_session.flush()

    response = client.get(url, headers=org["headers"])

    assert response.status_code == 200, response.text
    page = response.json()
    assert page["total"] == 1
    assert [(item["id"], item["research_task_ids"]) for item in page["items"]] == [
        (str(keyword.id), [shared_task_id])
    ]
    db_session.refresh(keyword)
    assert keyword.research_task_ids == stored_references
