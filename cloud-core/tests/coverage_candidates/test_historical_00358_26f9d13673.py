from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.workspace import WorkspaceCommand, WorkspaceCommandVersion
from app.services import workspace_service as svc


W = "/api/v1/workspace"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def test_plan_rejects_a_version_that_has_already_run(client, db_session, org):
    response = client.post(
        f"{W}/commands",
        headers=org["headers"],
        json={"text": "Show all unsupported statements in this section."},
    )
    assert response.status_code == 201, response.text

    command_id = uuid.UUID(response.json()["id"])
    db_session.expire_all()
    command = db_session.get(WorkspaceCommand, command_id)
    assert command is not None

    version = db_session.scalars(
        select(WorkspaceCommandVersion).where(
            WorkspaceCommandVersion.command_id == command_id
        )
    ).one()
    version.executed_at = datetime.now(timezone.utc)
    db_session.commit()

    with pytest.raises(HTTPException) as exc_info:
        svc.plan(db_session, command)

    assert exc_info.value.status_code == 409
    assert "already run" in exc_info.value.detail
    db_session.refresh(version)
    assert version.executed_at is not None


def test_plan_inherits_command_category_when_scope_does_not_specify_one(monkeypatch):
    category_id = uuid.uuid4()
    version = SimpleNamespace(
        executed_at=None,
        text="hello",
        intent=None,
        scope={},
        budget={},
        model_config_={},
        plan=None,
    )
    command = SimpleNamespace(
        knowledge_object_id=None,
        category_id=category_id,
        organization_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        last_activity_at=None,
    )

    class SessionStub:
        committed = False
        refreshed = None

        def commit(self):
            self.committed = True

        def refresh(self, obj):
            self.refreshed = obj

    db = SessionStub()
    monkeypatch.setattr(svc, "get_version", lambda _db, _cmd: version)

    result = svc.plan(db, command)

    assert result is version
    assert version.intent == "unknown"
    assert version.scope["category_id"] == str(category_id)
    assert version.plan["scope"]["category_id"] == str(category_id)
    assert version.plan["runs_a_model"] is False
    assert command.last_activity_at is not None
    assert db.committed is True
    assert db.refreshed is version
