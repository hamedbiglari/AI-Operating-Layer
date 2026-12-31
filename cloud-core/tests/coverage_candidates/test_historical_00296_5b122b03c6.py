"""Regression tests for workspace command unarchive behavior."""
from __future__ import annotations

import uuid

import pytest

from app.models.workspace import WorkspaceCommand


W = "/api/v1/workspace"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def _second_user(client, org, role="editor"):
    email = f"u{uuid.uuid4().hex[:8]}@example.com"
    created = client.post(
        "/api/v1/users",
        headers=org["headers"],
        json={
            "email": email,
            "name": "Second",
            "password": "second-pass-123",
            "role": role,
        },
    )
    assert created.status_code == 201, created.text
    token = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "second-pass-123"},
    )
    assert token.status_code == 200, token.text
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def _command_row(db_session, command_id):
    db_session.expire_all()
    return db_session.get(WorkspaceCommand, uuid.UUID(command_id))


def test_unarchive_clears_archived_at_and_persists(client, db_session, org):
    headers = org["headers"]
    created = client.post(
        f"{W}/commands",
        headers=headers,
        json={"text": "Keep this command available"},
    )
    assert created.status_code in (200, 201), created.text
    command_id = created.json()["id"]

    archived = client.post(f"{W}/commands/{command_id}/archive", headers=headers)
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"] is not None
    archived_row = _command_row(db_session, command_id)
    assert archived_row is not None
    assert archived_row.archived_at is not None

    restored = client.post(f"{W}/commands/{command_id}/unarchive", headers=headers)
    assert restored.status_code == 200, restored.text
    restored_body = restored.json()
    assert restored_body["id"] == command_id
    assert restored_body["archived_at"] is None

    restored_row = _command_row(db_session, command_id)
    assert restored_row is not None
    assert restored_row.archived_at is None

    fetched = client.get(f"{W}/commands/{command_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["archived_at"] is None

    repeated = client.post(f"{W}/commands/{command_id}/unarchive", headers=headers)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["archived_at"] is None


def test_unarchive_is_owner_scoped_and_does_not_mutate_another_users_command(
    client, db_session, org,
):
    owner_headers = org["headers"]
    other_headers = _second_user(client, org)

    created = client.post(
        f"{W}/commands",
        headers=owner_headers,
        json={"text": "Owner-only archived command"},
    )
    assert created.status_code in (200, 201), created.text
    command_id = created.json()["id"]

    archived = client.post(f"{W}/commands/{command_id}/archive", headers=owner_headers)
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"] is not None

    denied = client.post(f"{W}/commands/{command_id}/unarchive", headers=other_headers)
    assert denied.status_code == 404

    still_archived = _command_row(db_session, command_id)
    assert still_archived is not None
    assert still_archived.archived_at is not None

    restored = client.post(f"{W}/commands/{command_id}/unarchive", headers=owner_headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived_at"] is None

    restored_row = _command_row(db_session, command_id)
    assert restored_row is not None
    assert restored_row.archived_at is None
