from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.v1 import knowledge as knowledge_api
from app.db.session import get_db
from app.security.dependencies import get_current_user


@pytest.fixture
def knowledge_client(db_session):
    app = FastAPI()
    app.include_router(knowledge_api.router)

    current_user = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
    )

    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user] = lambda: current_user

    with TestClient(app) as client:
        yield client, current_user


def _revoke_path(object_id, share_id):
    for route in knowledge_api.router.routes:
        if getattr(route, "endpoint", None) is knowledge_api.revoke_knowledge_share:
            return route.path.format(
                object_id=object_id,
                share_id=share_id,
            )
    raise AssertionError("revoke_knowledge_share route was not found")


def test_revoke_knowledge_share_delegates_authenticated_owner_and_object(
    monkeypatch,
    knowledge_client,
    db_session,
):
    client, current_user = knowledge_client
    object_id = uuid4()
    share_id = uuid4()
    calls = []

    def fake_revoke(db, **kwargs):
        calls.append((db, kwargs))

    monkeypatch.setattr(
        knowledge_api.knowledge_sharing_service,
        "revoke_knowledge_share",
        fake_revoke,
    )

    response = client.delete(_revoke_path(object_id, share_id))

    assert response.status_code == 204
    assert response.content == b""
    assert calls == [
        (
            db_session,
            {
                "organization_id": current_user.organization_id,
                "owner_user_id": current_user.id,
                "knowledge_object_id": object_id,
                "share_id": share_id,
            },
        )
    ]


def test_revoke_knowledge_share_propagates_service_http_error(
    monkeypatch,
    knowledge_client,
):
    client, _ = knowledge_client
    object_id = uuid4()
    share_id = uuid4()

    def fail_revoke(db, **kwargs):
        raise HTTPException(status_code=404, detail="share not found")

    monkeypatch.setattr(
        knowledge_api.knowledge_sharing_service,
        "revoke_knowledge_share",
        fail_revoke,
    )

    response = client.delete(_revoke_path(object_id, share_id))

    assert response.status_code == 404
    assert response.json() == {"detail": "share not found"}
