"""Regression coverage for admin user-directory deleted-user inclusion."""
from __future__ import annotations

import uuid

from app.models.platform_admin import PlatformAdmin

A = "/api/v1/admin"
PASSWORD = "member-pass-12345"


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def _member(client, headers, email, name):
    response = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "email": email,
            "name": name,
            "password": PASSWORD,
            "role": "editor",
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_admin_list_users_include_deleted_returns_active_and_deleted_users(
    client, db_session, register_org,
):
    admin, organization = register_org(), register_org()
    _grant(db_session, admin)

    marker = uuid.uuid4().hex[:12]
    active = _member(
        client,
        organization["headers"],
        f"v2-{marker}-active@example.com",
        "Active Member",
    )
    deleted = _member(
        client,
        organization["headers"],
        f"v2-{marker}-deleted@example.com",
        "Deleted Member",
    )

    delete_response = client.delete(
        f"{A}/users/{deleted['id']}", headers=admin["headers"],
    )
    assert delete_response.status_code == 204, delete_response.text

    default_response = client.get(
        f"{A}/users",
        headers=admin["headers"],
        params={"q": marker},
    )
    assert default_response.status_code == 200, default_response.text
    default_page = default_response.json()
    assert default_page["total"] == 1
    assert [item["id"] for item in default_page["items"]] == [active["id"]]

    include_response = client.get(
        f"{A}/users",
        headers=admin["headers"],
        params={"q": marker, "include_deleted": "true"},
    )
    assert include_response.status_code == 200, include_response.text
    include_page = include_response.json()
    assert include_page["total"] == 2
    assert {item["id"] for item in include_page["items"]} == {
        active["id"],
        deleted["id"],
    }

    by_id = {item["id"]: item for item in include_page["items"]}
    assert by_id[active["id"]]["deleted_at"] is None
    assert by_id[deleted["id"]]["deleted_at"] is not None

    trash_response = client.get(
        f"{A}/users",
        headers=admin["headers"],
        params={
            "q": marker,
            "include_deleted": "true",
            "deleted_only": "true",
        },
    )
    assert trash_response.status_code == 200, trash_response.text
    trash_page = trash_response.json()
    assert trash_page["total"] == 1
    assert [item["id"] for item in trash_page["items"]] == [deleted["id"]]
