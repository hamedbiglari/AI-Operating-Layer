"""Regression coverage for idempotent platform-admin user deletion."""
from __future__ import annotations

import uuid

from sqlalchemy import text

from app.models.platform_admin import PlatformAdmin


ADMIN_PREFIX = "/api/v1/admin"
PASSWORD = "member-pass-12345"


def _grant_platform_admin(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def _create_member(client, headers, role="editor"):
    response = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "email": f"deleted-{uuid.uuid4().hex[:8]}@example.com",
            "name": "Deleted User",
            "password": PASSWORD,
            "role": role,
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_deleting_an_already_deleted_user_is_a_noop(client, db_session, register_org):
    admin = register_org()
    organization = register_org()
    _grant_platform_admin(db_session, admin)
    member = _create_member(client, organization["headers"])

    first = client.delete(f"{ADMIN_PREFIX}/users/{member['id']}", headers=admin["headers"])
    assert first.status_code == 204
    assert first.content == b""

    state_query = text(
        "SELECT deleted_at, deleted_by_id FROM users WHERE id = :user_id"
    )
    audit_query = text(
        "SELECT COUNT(*) FROM audit_logs "
        "WHERE resource_id = :user_id AND action = 'user.deleted'"
    )

    first_state = db_session.execute(state_query, {"user_id": member["id"]}).one()
    assert first_state.deleted_at is not None
    assert str(first_state.deleted_by_id) == admin["user"]["id"]
    assert db_session.execute(audit_query, {"user_id": member["id"]}).scalar_one() == 1

    second = client.delete(f"{ADMIN_PREFIX}/users/{member['id']}", headers=admin["headers"])
    assert second.status_code == 204
    assert second.content == b""

    second_state = db_session.execute(state_query, {"user_id": member["id"]}).one()
    assert second_state.deleted_at == first_state.deleted_at
    assert second_state.deleted_by_id == first_state.deleted_by_id
    assert db_session.execute(audit_query, {"user_id": member["id"]}).scalar_one() == 1
