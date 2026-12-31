"""Regression coverage for manual campaign locale resolution in send_campaign_to_user."""
from __future__ import annotations

import uuid

from sqlalchemy import delete, select

from app.models.lifecycle_email import EmailOutbox
from app.models.platform_admin import PlatformAdmin
from app.models.user import User
from app.models.user_preferences import UserPreferences


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def _assert_welcome_outbox(db, user, language):
    rows = db.scalars(select(EmailOutbox).where(
        EmailOutbox.user_id == user.id,
        EmailOutbox.campaign_key == "welcome",
        EmailOutbox.language == language,
    )).all()
    assert any(
        row.organization_id == user.organization_id
        and row.recipient == user.email
        and row.kind == "transactional"
        for row in rows
    )


def test_send_campaign_explicit_language_bypasses_auto_preference_lookup(
    client, db_session, register_org,
):
    target, operator = register_org(), register_org()
    _grant(db_session, operator)
    target_user = db_session.get(User, uuid.UUID(target["user"]["id"]))
    db_session.add(UserPreferences(
        organization_id=target_user.organization_id,
        user_id=target_user.id,
        language="fa",
    ))
    db_session.flush()

    response = client.post(
        f"/api/v1/admin/email/campaigns/welcome/users/{target_user.id}/send",
        headers=operator["headers"],
        json={"language": "en"},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["language"] == "en"
    assert body["status"] == "pending"
    _assert_welcome_outbox(db_session, target_user, "en")


def test_send_campaign_auto_without_preference_defaults_to_english(
    client, db_session, register_org,
):
    target, operator = register_org(), register_org()
    _grant(db_session, operator)
    target_user = db_session.get(User, uuid.UUID(target["user"]["id"]))
    db_session.execute(delete(UserPreferences).where(
        UserPreferences.organization_id == target_user.organization_id,
        UserPreferences.user_id == target_user.id,
    ))
    db_session.flush()

    response = client.post(
        f"/api/v1/admin/email/campaigns/welcome/users/{target_user.id}/send",
        headers=operator["headers"],
        json={"language": "auto"},
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["language"] == "en"
    assert body["status"] == "pending"
    _assert_welcome_outbox(db_session, target_user, "en")
