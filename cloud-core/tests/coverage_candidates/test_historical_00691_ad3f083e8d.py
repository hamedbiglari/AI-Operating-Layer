"""Regression tests for GET /knowledge/shared-with-me."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import knowledge


@pytest.fixture
def shared_knowledge_api(monkeypatch):
    user = SimpleNamespace(id=uuid4(), organization_id=uuid4())
    db = MagicMock()
    expected = [
        {
            "id": str(uuid4()),
            "title": "Shared policy",
            "shared_by": str(uuid4()),
        }
    ]
    calls = []

    def fake_list_shared_with_user(
        session, *, organization_id, recipient_user_id
    ):
        calls.append((session, organization_id, recipient_user_id))
        return expected

    monkeypatch.setattr(
        knowledge.knowledge_sharing_service,
        "list_shared_with_user",
        fake_list_shared_with_user,
    )

    app = FastAPI()
    app.include_router(knowledge.router)
    app.dependency_overrides[knowledge.get_current_user] = lambda: user
    app.dependency_overrides[knowledge.get_db] = lambda: db

    route = next(
        route
        for route in app.routes
        if getattr(route, "endpoint", None) is knowledge.list_shared_knowledge
    )

    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            path=route.path,
            user=user,
            db=db,
            expected=expected,
            calls=calls,
        )


def test_list_shared_knowledge_returns_service_result(shared_knowledge_api):
    response = shared_knowledge_api.client.get(shared_knowledge_api.path)

    assert response.status_code == 200
    assert response.json() == shared_knowledge_api.expected


def test_list_shared_knowledge_forwards_authenticated_scope(shared_knowledge_api):
    shared_knowledge_api.client.get(shared_knowledge_api.path)

    assert len(shared_knowledge_api.calls) == 1
    session, organization_id, recipient_user_id = shared_knowledge_api.calls[0]
    assert session is shared_knowledge_api.db
    assert organization_id == shared_knowledge_api.user.organization_id
    assert recipient_user_id == shared_knowledge_api.user.id
