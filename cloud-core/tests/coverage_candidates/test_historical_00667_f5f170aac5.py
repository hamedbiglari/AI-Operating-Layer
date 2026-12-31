"""Regression coverage for workspace_service.get_version."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.models.workspace import WorkspaceCommand
from app.services import workspace_service as svc


WORKSPACE = "/api/v1/workspace"


def _create_command(client, headers):
    response = client.post(
        f"{WORKSPACE}/commands",
        headers=headers,
        json={"text": "Analyze human studies on safety."},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_get_version_returns_current_version_when_version_is_omitted(
    client, db_session, funded_register_org,
):
    org = funded_register_org()
    created = _create_command(client, org["headers"])

    command = db_session.get(WorkspaceCommand, uuid.UUID(created["id"]))
    assert command is not None

    version = svc.get_version(db_session, command)

    assert version.command_id == command.id
    assert version.version == command.current_version


def test_get_version_raises_404_for_missing_version(
    client, db_session, funded_register_org,
):
    org = funded_register_org()
    created = _create_command(client, org["headers"])

    command = db_session.get(WorkspaceCommand, uuid.UUID(created["id"]))
    assert command is not None

    missing_version = (command.current_version or 1) + 1000
    with pytest.raises(HTTPException) as exc_info:
        svc.get_version(db_session, command, version=missing_version)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Version not found."
