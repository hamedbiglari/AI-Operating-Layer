from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.models.workspace import WorkspaceCommand
from app.services import workspace_service as svc


W = "/api/v1/workspace"


def test_start_rejects_a_version_that_has_already_executed(
    client, db_session, funded_register_org,
):
    org = funded_register_org()
    created = client.post(
        f"{W}/commands",
        headers=org["headers"],
        json={"text": "Analyze all human studies on safety."},
    )
    assert created.status_code in (200, 201), created.text
    command_id = uuid.UUID(created.json()["id"])

    db_session.expire_all()
    command = db_session.get(WorkspaceCommand, command_id)
    assert command is not None
    version = svc.get_version(db_session, command)
    assert version.executed_at is None

    executed_at = datetime.now(timezone.utc)
    version.executed_at = executed_at
    db_session.flush()

    before_state = command.state
    before_last_executed_version = command.last_executed_version
    before_last_activity_at = command.last_activity_at
    before_error = command.error
    before_execution_state = version.execution_state

    with pytest.raises(HTTPException) as exc_info:
        svc.start(db_session, command)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == (
        "This version has already run. Use regenerate to run it again as a new version."
    )
    assert command.state == before_state
    assert command.last_executed_version == before_last_executed_version
    assert command.last_activity_at == before_last_activity_at
    assert command.error == before_error
    assert version.execution_state == before_execution_state
    assert version.executed_at == executed_at
