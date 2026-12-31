"""Regression tests for PUT /users/me/support-access persistence branches."""
from sqlalchemy import select

from app.models.support_access_grant import SupportAccessGrant


ACCESS_PATH = "/api/v1/users/me/support-access"


def test_revoke_existing_grant_marks_revoked_and_returns_inactive(
    client, db_session, register_org,
):
    owner = register_org()
    headers = owner["headers"]

    granted = client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": True, "duration_hours": 3},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["active"] is True

    db_session.expire_all()
    rows = db_session.scalars(select(SupportAccessGrant)).all()
    assert len(rows) == 1
    row = rows[0]
    original_granted_at = row.granted_at
    original_expires_at = row.expires_at
    assert row.revoked_at is None

    revoked = client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": False, "duration_hours": 3},
    )
    assert revoked.status_code == 200, revoked.text
    body = revoked.json()
    assert body["active"] is False
    assert body.get("scopes", []) == []
    assert body["raw_sources_or_knowledge_content_allowed"] is False

    db_session.expire_all()
    rows = db_session.scalars(select(SupportAccessGrant)).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.revoked_at is not None
    assert row.granted_at == original_granted_at
    assert row.expires_at == original_expires_at


def test_disable_without_existing_grant_is_a_noop(
    client, db_session, register_org,
):
    owner = register_org()
    headers = owner["headers"]

    response = client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": False, "duration_hours": 3},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["active"] is False
    assert body.get("scopes", []) == []
    assert body["raw_sources_or_knowledge_content_allowed"] is False

    db_session.expire_all()
    assert db_session.scalars(select(SupportAccessGrant)).all() == []


def test_repeated_revoke_preserves_existing_revocation_timestamp(
    client, db_session, register_org,
):
    owner = register_org()
    headers = owner["headers"]

    assert client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": True, "duration_hours": 3},
    ).status_code == 200

    first_revoke = client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": False, "duration_hours": 3},
    )
    assert first_revoke.status_code == 200, first_revoke.text

    db_session.expire_all()
    first_row = db_session.scalar(select(SupportAccessGrant))
    assert first_row is not None
    first_revoked_at = first_row.revoked_at
    assert first_revoked_at is not None

    second_revoke = client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": False, "duration_hours": 3},
    )
    assert second_revoke.status_code == 200, second_revoke.text
    assert second_revoke.json()["active"] is False

    db_session.expire_all()
    second_row = db_session.scalar(select(SupportAccessGrant))
    assert second_row is not None
    assert second_row.revoked_at == first_revoked_at


def test_regrant_after_revoke_clears_revocation_and_sets_new_window(
    client, db_session, register_org,
):
    owner = register_org()
    headers = owner["headers"]

    assert client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": True, "duration_hours": 3},
    ).status_code == 200
    assert client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": False, "duration_hours": 3},
    ).status_code == 200

    regranted = client.put(
        ACCESS_PATH,
        headers=headers,
        json={"enabled": True, "duration_hours": 3},
    )
    assert regranted.status_code == 200, regranted.text
    body = regranted.json()
    assert body["active"] is True
    assert body["scopes"] == ["account_profile", "library_structure"]
    assert body["raw_sources_or_knowledge_content_allowed"] is False

    db_session.expire_all()
    row = db_session.scalar(select(SupportAccessGrant))
    assert row is not None
    assert row.revoked_at is None
    assert row.last_accessed_at is None
    assert row.expires_at > row.granted_at
