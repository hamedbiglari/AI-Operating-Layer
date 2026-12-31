"""Regression coverage for knowledge web search run creation branches."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_web_search import (
    KnowledgeWebSearchCredential,
    KnowledgeWebSearchRun,
)
from app.services import knowledge_web_search_service as search


def _create_knowledge(client, db_session, register_org):
    account = register_org()
    response = client.post(
        "/api/v1/knowledge",
        headers=account["headers"],
        json={"canonical_name": "Coffee chemistry", "object_type": "topic"},
    )
    assert response.status_code == 201, response.text
    knowledge = db_session.get(KnowledgeObject, uuid.UUID(response.json()["id"]))
    assert knowledge is not None
    return account, knowledge


def _configure_search(db_session, organization_id):
    db_session.add(
        KnowledgeWebSearchCredential(
            organization_id=organization_id,
            provider="brave",
            credential_ciphertext="encrypted-fixture",
            credential_last4="cret",
        )
    )
    db_session.flush()


def test_create_run_requires_organization_search_credential(client, db_session, register_org):
    _, knowledge = _create_knowledge(client, db_session, register_org)
    organization_id = knowledge.organization_id

    assert db_session.scalars(
        select(KnowledgeWebSearchRun).where(
            KnowledgeWebSearchRun.organization_id == organization_id
        )
    ).all() == []

    with pytest.raises(HTTPException) as caught:
        search.create_run(
            db_session,
            organization_id=organization_id,
            owner_user_id=knowledge.owner_user_id,
            knowledge=knowledge,
            gap=None,
            mode="manual_update",
            supplied_queries=["coffee safety"],
            requested_depth=5,
            country="US",
            search_lang="en",
        )

    assert caught.value.status_code == 503
    assert caught.value.detail == "Online source search is not configured by an administrator"
    assert db_session.scalars(
        select(KnowledgeWebSearchRun).where(
            KnowledgeWebSearchRun.organization_id == organization_id
        )
    ).all() == []


def test_create_run_without_commit_flushes_queued_run(client, db_session, register_org):
    _, knowledge = _create_knowledge(client, db_session, register_org)
    organization_id = knowledge.organization_id
    _configure_search(db_session, organization_id)

    run = search.create_run(
        db_session,
        organization_id=organization_id,
        owner_user_id=knowledge.owner_user_id,
        knowledge=knowledge,
        gap=None,
        mode="manual_update",
        supplied_queries=["Coffee   chemistry", " coffee chemistry ", "coffee safety"],
        requested_depth=7,
        country="US",
        search_lang="en",
        commit=False,
    )

    assert run.id is not None
    assert run.organization_id == organization_id
    assert run.owner_user_id == knowledge.owner_user_id
    assert run.knowledge_object_id == knowledge.id
    assert run.gap_id is None
    assert run.mode == "manual_update"
    assert run.provider == "brave"
    assert run.status == "queued"
    assert run.queries == ["Coffee chemistry", "coffee safety"]
    assert run.requested_depth == 7
    assert run.country == "US"
    assert run.search_lang == "en"
    assert db_session.get(KnowledgeWebSearchRun, run.id) is run
    assert db_session.scalar(
        select(KnowledgeWebSearchRun).where(KnowledgeWebSearchRun.id == run.id)
    ) is run
