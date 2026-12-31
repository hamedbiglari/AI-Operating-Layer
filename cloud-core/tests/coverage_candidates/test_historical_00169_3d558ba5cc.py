"""Regression tests for ResearchProject creation privacy and ownership guards."""

import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models.enums import ResearchMode, ResearchProjectStatus
from app.models.knowledge_gap import KnowledgeGap
from app.models.research_project import ResearchProject
from app.services.research_project_service import create_research_project


def _create_gap(client: TestClient, headers: dict) -> dict:
    knowledge_object = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    ).json()
    return client.post(
        "/api/v1/knowledge-gaps",
        json={
            "knowledge_object_id": knowledge_object["id"],
            "gap_type": "evidence_gap",
            "description": "Missing evidence.",
        },
        headers=headers,
    ).json()


def _org_ids(org: dict) -> tuple[uuid.UUID, uuid.UUID]:
    return uuid.UUID(org["organization"]["id"]), uuid.UUID(org["user"]["id"])


def _projects_for_org(db_session, organization_id: uuid.UUID) -> list[ResearchProject]:
    return list(
        db_session.execute(
            select(ResearchProject).where(ResearchProject.organization_id == organization_id)
        ).scalars()
    )


def _set_gap_privacy(
    db_session,
    gap_id: str,
    *,
    privacy_state: str,
    owner_user_id: uuid.UUID | None = None,
) -> None:
    gap = db_session.get(KnowledgeGap, uuid.UUID(gap_id))
    assert gap is not None
    gap.privacy_state = privacy_state
    gap.owner_user_id = owner_user_id
    db_session.flush()


def test_create_research_project_rejects_quarantined_gap(
    client: TestClient, register_org, db_session
) -> None:
    org = register_org()
    organization_id, actor_user_id = _org_ids(org)
    gap = _create_gap(client, org["headers"])
    _set_gap_privacy(db_session, gap["id"], privacy_state="quarantined")

    with pytest.raises(HTTPException) as exc_info:
        create_research_project(
            db_session,
            organization_id=organization_id,
            name="Quarantined gap project",
            objective="Must not be created.",
            mode=ResearchMode.GAP_DRIVEN,
            knowledge_gap_id=uuid.UUID(gap["id"]),
            actor_user_id=actor_user_id,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge gap not found"
    assert _projects_for_org(db_session, organization_id) == []


def test_create_research_project_rejects_quarantined_gap_returned_by_lookup(
    client: TestClient, register_org, db_session, monkeypatch
) -> None:
    org = register_org()
    organization_id, actor_user_id = _org_ids(org)
    gap = _create_gap(client, org["headers"])
    _set_gap_privacy(db_session, gap["id"], privacy_state="quarantined")
    persisted_gap = db_session.get(KnowledgeGap, uuid.UUID(gap["id"]))
    assert persisted_gap is not None
    assert persisted_gap.privacy_state == "quarantined"

    from app.services import research_project_service

    def return_persisted_gap(*args, **kwargs):
        assert kwargs["gap_id"] == persisted_gap.id
        assert kwargs["organization_id"] == organization_id
        assert kwargs["user_id"] == actor_user_id
        return persisted_gap

    monkeypatch.setattr(
        research_project_service,
        "get_knowledge_gap_or_404",
        return_persisted_gap,
    )

    with pytest.raises(HTTPException) as exc_info:
        research_project_service.create_research_project(
            db_session,
            organization_id=organization_id,
            name="Quarantined gap project",
            objective="Must not be created.",
            mode=ResearchMode.GAP_DRIVEN,
            knowledge_gap_id=uuid.UUID(gap["id"]),
            actor_user_id=actor_user_id,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge gap not found"
    assert _projects_for_org(db_session, organization_id) == []


def test_create_research_project_rejects_private_gap_with_foreign_requested_owner(
    client: TestClient, register_org, db_session
) -> None:
    org = register_org()
    organization_id, actor_user_id = _org_ids(org)
    gap = _create_gap(client, org["headers"])
    _set_gap_privacy(
        db_session,
        gap["id"],
        privacy_state="private",
        owner_user_id=actor_user_id,
    )

    with pytest.raises(HTTPException) as exc_info:
        create_research_project(
            db_session,
            organization_id=organization_id,
            name="Private gap project",
            objective="Must not be created.",
            mode=ResearchMode.GAP_DRIVEN,
            knowledge_gap_id=uuid.UUID(gap["id"]),
            actor_user_id=actor_user_id,
            owner_user_id=uuid.uuid4(),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge gap not found"
    assert _projects_for_org(db_session, organization_id) == []


def test_create_research_project_rejects_shared_gap_with_foreign_requested_owner(
    client: TestClient, register_org, db_session
) -> None:
    org = register_org()
    organization_id, actor_user_id = _org_ids(org)
    gap = _create_gap(client, org["headers"])
    _set_gap_privacy(db_session, gap["id"], privacy_state="shared")

    with pytest.raises(HTTPException) as exc_info:
        create_research_project(
            db_session,
            organization_id=organization_id,
            name="Shared gap project",
            objective="Must not be created.",
            mode=ResearchMode.GAP_DRIVEN,
            knowledge_gap_id=uuid.UUID(gap["id"]),
            actor_user_id=actor_user_id,
            owner_user_id=uuid.uuid4(),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Knowledge gap not found"
    assert _projects_for_org(db_session, organization_id) == []


def test_create_research_project_rejects_foreign_requested_owner_without_gap(
    register_org, db_session
) -> None:
    org = register_org()
    organization_id, actor_user_id = _org_ids(org)

    with pytest.raises(HTTPException) as exc_info:
        create_research_project(
            db_session,
            organization_id=organization_id,
            name="Owner mismatch project",
            objective="Must not be created.",
            mode=ResearchMode.EXPLORATORY,
            knowledge_gap_id=None,
            actor_user_id=actor_user_id,
            owner_user_id=uuid.uuid4(),
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Research project not found"
    assert _projects_for_org(db_session, organization_id) == []


def test_create_research_project_from_private_gap_assigns_actor_as_owner(
    client: TestClient, register_org, db_session
) -> None:
    org = register_org()
    organization_id, actor_user_id = _org_ids(org)
    gap = _create_gap(client, org["headers"])
    _set_gap_privacy(
        db_session,
        gap["id"],
        privacy_state="private",
        owner_user_id=actor_user_id,
    )

    project = create_research_project(
        db_session,
        organization_id=organization_id,
        name="Private gap project",
        objective="Use the actor-owned private gap.",
        mode=ResearchMode.GAP_DRIVEN,
        knowledge_gap_id=uuid.UUID(gap["id"]),
        actor_user_id=actor_user_id,
    )

    assert project.organization_id == organization_id
    assert project.knowledge_gap_id == uuid.UUID(gap["id"])
    assert project.owner_user_id == actor_user_id
    assert project.privacy_state == "private"
    assert project.status == ResearchProjectStatus.DRAFT
    assert len(_projects_for_org(db_session, organization_id)) == 1
