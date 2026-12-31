"""Regression tests for Knowledge web-search query preparation."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.ai_center import KnowledgeKeyword
from app.models.knowledge_object import KnowledgeObject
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
    return knowledge


def test_saved_keywords_without_rows_falls_back_to_canonical_name(
    client, db_session, register_org,
):
    knowledge = _create_knowledge(client, db_session, register_org)

    queries = search._queries_for_run(
        db_session,
        mode="saved_keywords",
        knowledge=knowledge,
        gap=None,
        supplied=["must be ignored in saved-keyword mode"],
    )

    assert queries == ["Coffee chemistry"]


def test_saved_keywords_use_stored_rows_and_ignore_supplied_queries(
    client, db_session, register_org,
):
    knowledge = _create_knowledge(client, db_session, register_org)
    db_session.add(KnowledgeKeyword(
        organization_id=knowledge.organization_id,
        knowledge_object_id=knowledge.id,
        keyword="  Coffee   safety  ",
        normalized=search.normalize_query("Coffee safety"),
    ))
    db_session.flush()

    queries = search._queries_for_run(
        db_session,
        mode="saved_keywords",
        knowledge=knowledge,
        gap=None,
        supplied=["must be ignored in saved-keyword mode"],
    )

    assert queries == ["Coffee safety"]


def test_manual_query_longer_than_limit_is_rejected(
    client, db_session, register_org,
):
    knowledge = _create_knowledge(client, db_session, register_org)

    with pytest.raises(HTTPException) as caught:
        search._queries_for_run(
            db_session,
            mode="manual_update",
            knowledge=knowledge,
            gap=None,
            supplied=["x" * (search.MAX_QUERY_LENGTH + 1)],
        )

    assert caught.value.status_code == 422
    assert str(search.MAX_QUERY_LENGTH) in caught.value.detail


def test_run_with_more_than_maximum_distinct_queries_is_rejected(
    client, db_session, register_org,
):
    knowledge = _create_knowledge(client, db_session, register_org)
    supplied = [f"distinct query {index}" for index in range(search.MAX_QUERIES_PER_RUN + 1)]

    with pytest.raises(HTTPException) as caught:
        search._queries_for_run(
            db_session,
            mode="manual_update",
            knowledge=knowledge,
            gap=None,
            supplied=supplied,
        )

    assert caught.value.status_code == 422
    assert str(search.MAX_QUERIES_PER_RUN) in caught.value.detail
