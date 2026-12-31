"""Regression tests for admin user restoration, including the active-user no-op branch."""
from __future__ import annotations

import uuid

from sqlalchemy import text

from app.models.platform_admin import PlatformAdmin


A = "/api/v1/admin"
PASSWORD = "member-pass-12345"


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def _member(client, headers, role, name="Member"):
    response = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "email": f"{name.lower()}-{uuid.uuid4().hex[:6]}@example.com",
            "name": name,
            "password": PASSWORD,
            "role": role,
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _login(client, email):
    return client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": PASSWORD},
    )


def _deletion_state(db, user_id):
    return db.execute(
        text("SELECT deleted_at, deleted_by_id FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).one()


def test_restore_active_user_is_a_noop_and_does_not_audit(client, db_session, register_org):
    admin, organization = register_org(), register_org()
    _grant(db_session, admin)
    member = _member(client, organization["headers"], "editor", "Nora")

    deleted_at, deleted_by_id = _deletion_state(db_session, member["id"])
    assert deleted_at is None
    assert deleted_by_id is None

    response = client.post(
        f"{A}/users/{member['id']}/restore",
        headers=admin["headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == member["id"]
    assert body["email"] == member["email"]
    assert body["deleted_at"] is None

    deleted_at, deleted_by_id = _deletion_state(db_session, member["id"])
    assert deleted_at is None
    assert deleted_by_id is None

    restored_audits = db_session.execute(
        text(
            "SELECT COUNT(*) FROM audit_logs "
            "WHERE resource_id = :user_id AND action = 'user.restored'"
        ),
        {"user_id": member["id"]},
    ).scalar_one()
    assert restored_audits == 0
    assert _login(client, member["email"]).status_code == 200


def test_restore_deleted_user_clears_deletion_metadata_and_audits(client, db_session, register_org):
    admin, organization = register_org(), register_org()
    _grant(db_session, admin)
    member = _member(client, organization["headers"], "editor", "Edith")

    deleted = client.delete(
        f"{A}/users/{member['id']}",
        headers=admin["headers"],
    )
    assert deleted.status_code == 204, deleted.text

    deleted_at, deleted_by_id = _deletion_state(db_session, member["id"])
    assert deleted_at is not None
    assert str(deleted_by_id) == admin["user"]["id"]

    restored = client.post(
        f"{A}/users/{member['id']}/restore",
        headers=admin["headers"],
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["deleted_at"] is None

    deleted_at, deleted_by_id = _deletion_state(db_session, member["id"])
    assert deleted_at is None
    assert deleted_by_id is None

    actions = db_session.execute(
        text(
            "SELECT action FROM audit_logs "
            "WHERE resource_id = :user_id AND action LIKE 'user.%' "
            "ORDER BY created_at"
        ),
        {"user_id": member["id"]},
    ).scalars().all()
    assert "user.restored" in actions
    assert _login(client, member["email"]).status_code == 200
