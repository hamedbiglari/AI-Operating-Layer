"""Regression coverage for workspace command version listing (V2-TASK-00503)."""
from __future__ import annotations

import uuid

import pytest


W = "/api/v1/workspace"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def _second_user(client, org):
    email = f"u{uuid.uuid4().hex[:8]}@example.com"
    response = client.post(
        "/api/v1/users",
        headers=org["headers"],
        json={
            "email": email,
            "name": "Second",
            "password": "second-pass-123",
            "role": "editor",
        },
    )
    assert response.status_code == 201, response.text
    token = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "second-pass-123"},
    )
    assert token.status_code == 200, token.text
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def test_versions_returns_only_the_commands_current_version(client, org):
    headers = org["headers"]
    created = client.post(
        f"{W}/commands",
        headers=headers,
        json={"text": "Analyze human studies on safety."},
    )
    assert created.status_code == 201, created.text
    command = created.json()

    other = client.post(
        f"{W}/commands",
        headers=headers,
        json={"text": "Unrelated command text."},
    )
    assert other.status_code == 201, other.text

    revision = command["current"]["draft_revision"]
    updated_text = "Analyze human studies on safety and efficacy."
    saved = client.put(
        f"{W}/commands/{command['id']}/draft",
        headers=headers,
        json={"text": updated_text, "base_revision": revision},
    )
    assert saved.status_code == 200, saved.text
    saved_version = saved.json()["version"]
    assert saved_version["text"] == updated_text
    assert saved_version["draft_revision"] == revision + 1

    listed = client.get(f"{W}/commands/{command['id']}/versions", headers=headers)
    assert listed.status_code == 200, listed.text
    versions = listed.json()
    assert isinstance(versions, list)
    assert versions == [saved_version]
    assert versions[0]["text"] == updated_text
    assert versions[0]["version"] == command["current"]["version"]


def test_versions_are_owner_scoped(client, org):
    owner_headers = org["headers"]
    created = client.post(
        f"{W}/commands",
        headers=owner_headers,
        json={"text": "Private workspace command."},
    )
    assert created.status_code == 201, created.text
    command_id = created.json()["id"]

    other_headers = _second_user(client, org)
    forbidden = client.get(f"{W}/commands/{command_id}/versions", headers=other_headers)
    assert forbidden.status_code == 404

    allowed = client.get(f"{W}/commands/{command_id}/versions", headers=owner_headers)
    assert allowed.status_code == 200, allowed.text
    assert isinstance(allowed.json(), list)
