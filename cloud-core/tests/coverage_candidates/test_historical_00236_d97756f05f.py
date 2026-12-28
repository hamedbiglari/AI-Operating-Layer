from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.admin import revoke_support_sessions
from app.models.audit_log import AuditLog
from app.models.auth_session import AuthSession
from app.models.organization import Organization
from app.models.user import User


@pytest.fixture
def support_users(db_session):
    operator_org = Organization(name="Support operator", slug=uuid4().hex)
    customer_org = Organization(name="Support customer", slug=uuid4().hex)
    db_session.add_all([operator_org, customer_org])
    db_session.flush()

    actor = User(organization_id=operator_org.id, name="Operator", email=f"{uuid4().hex}@example.test", auth_version=3)
    target = User(organization_id=customer_org.id, name="Customer", email=f"{uuid4().hex}@example.test", auth_version=7)
    db_session.add_all([actor, target])
    db_session.flush()
    return actor, target


def _session_for(user, expires_at, revoked_at=None):
    return AuthSession(
        organization_id=user.organization_id,
        user_id=user.id,
        token_hash=uuid4().hex * 2,
        expires_at=expires_at,
        revoked_at=revoked_at,
        revoked_reason="logout" if revoked_at is not None else None,
    )


def _revocation_audits(db, actor):
    return db.scalars(select(AuditLog).where(
        AuditLog.user_id == actor.id,
        AuditLog.action == "support_access.sessions_revoked",
    )).all()


@pytest.mark.parametrize("live_count", [0, 2])
def test_revoke_support_sessions_updates_target_and_audits(db_session, support_users, live_count):
    actor, target = support_users
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=1)
    logged_out_at = now - timedelta(minutes=5)
    already_revoked = _session_for(target, expires_at, logged_out_at)
    operator_session = _session_for(actor, expires_at)
    live_sessions = [_session_for(target, expires_at) for _ in range(live_count)]
    db_session.add_all([already_revoked, operator_session, *live_sessions])
    db_session.flush()

    result = revoke_support_sessions(user_id=target.id, actor=actor, db=db_session)

    assert result == {"revoked_sessions": live_count, "access_tokens_invalidated": True}
    db_session.expire_all()
    assert target.auth_version == 8
    assert actor.auth_version == 3
    assert (already_revoked.revoked_at, already_revoked.revoked_reason) == (logged_out_at, "logout")
    assert (operator_session.revoked_at, operator_session.revoked_reason) == (None, None)
    for session in live_sessions:
        assert session.revoked_reason == "admin_revoked"
        assert session.revoked_at is not None
        assert session.revoked_at > logged_out_at
        assert session.revoked_at == live_sessions[0].revoked_at

    [audit] = _revocation_audits(db_session, actor)
    assert audit.organization_id == target.organization_id
    assert audit.resource_type == "support_access"
    assert audit.resource_id == target.id
    assert audit.new_value == {
        "subject_user_id": str(target.id),
        "scope": "sessions_revoked",
        "revoked_sessions": live_count,
        "auth_version": 8,
    }


@pytest.mark.parametrize(
    ("self_revoke", "status_code", "detail"),
    [
        (False, 404, "User not found."),
        (True, 409, "Administrators cannot revoke their own session from this action."),
    ],
)
def test_revoke_support_sessions_rejects_invalid_target_without_writes(
    db_session, support_users, self_revoke, status_code, detail,
):
    actor, target = support_users
    expires_at = datetime.now(timezone.utc) + timedelta(days=1)
    actor_session = _session_for(actor, expires_at)
    target_session = _session_for(target, expires_at)
    db_session.add_all([actor_session, target_session])
    db_session.flush()
    requested_id = actor.id if self_revoke else uuid4()

    with pytest.raises(HTTPException) as exc_info:
        revoke_support_sessions(user_id=requested_id, actor=actor, db=db_session)

    assert (exc_info.value.status_code, exc_info.value.detail) == (status_code, detail)
    assert (actor.auth_version, target.auth_version) == (3, 7)
    assert (actor_session.revoked_at, actor_session.revoked_reason) == (None, None)
    assert (target_session.revoked_at, target_session.revoked_reason) == (None, None)
    assert _revocation_audits(db_session, actor) == []
