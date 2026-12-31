"""Batch 23 security tests for get_current_user failure branches."""
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.models.enums import OrganizationStatus, UserRole, UserStatus
from app.models.organization import Organization
from app.models.user import User
from app.security.dependencies import get_current_user
from app.security.tokens import create_access_token


def _org_user(db_session):
    now = datetime.now(timezone.utc)
    org = Organization(
        id=uuid.uuid4(), name="Batch 23 Org", slug=uuid.uuid4().hex,
        status=OrganizationStatus.ACTIVE, created_at=now, updated_at=now,
    )
    user = User(
        id=uuid.uuid4(), organization_id=org.id, email=f"{uuid.uuid4().hex}@example.dev",
        name="Owner", password_hash="x", role=UserRole.OWNER, status=UserStatus.ACTIVE,
        auth_version=0, created_at=now, updated_at=now,
    )
    db_session.add_all([org, user])
    db_session.flush()
    return org, user


def _token(user):
    return create_access_token(user_id=str(user.id), organization_id=str(user.organization_id), role=user.role.value)


def test_missing_token_is_rejected(db_session):
    with pytest.raises(HTTPException) as exc:
        get_current_user(token=None, db=db_session)
    assert exc.value.status_code == 401


def test_malformed_token_is_rejected(db_session):
    with pytest.raises(HTTPException) as exc:
        get_current_user(token="not-a-jwt", db=db_session)
    assert exc.value.status_code == 401


def test_deleted_user_token_is_rejected(db_session):
    _, user = _org_user(db_session)
    user.deleted_at = datetime.now(timezone.utc)
    db_session.flush()
    with pytest.raises(HTTPException) as exc:
        get_current_user(token=_token(user), db=db_session)
    assert exc.value.status_code == 401


def test_auth_version_mismatch_is_rejected(db_session):
    _, user = _org_user(db_session)
    user.auth_version = 7
    db_session.flush()
    with pytest.raises(HTTPException) as exc:
        get_current_user(token=_token(user), db=db_session)
    assert exc.value.status_code == 401


def test_inactive_user_is_rejected(db_session):
    _, user = _org_user(db_session)
    user.status = UserStatus.SUSPENDED
    db_session.flush()
    with pytest.raises(HTTPException) as exc:
        get_current_user(token=_token(user), db=db_session)
    assert exc.value.status_code == 403


def test_inactive_organization_is_rejected(db_session):
    org, user = _org_user(db_session)
    org.status = OrganizationStatus.CANCELLED
    db_session.flush()
    with pytest.raises(HTTPException) as exc:
        get_current_user(token=_token(user), db=db_session)
    assert exc.value.status_code == 403


def test_valid_user_is_returned(db_session):
    _, user = _org_user(db_session)
    assert get_current_user(token=_token(user), db=db_session).id == user.id


def test_require_roles_rejects_wrong_role() -> None:
    from app.security.dependencies import require_roles

    dependency = require_roles(UserRole.OWNER)
    user = User(role=UserRole.VIEWER)
    with pytest.raises(HTTPException) as exc:
        dependency(current_user=user)
    assert exc.value.status_code == 403


def test_require_roles_returns_matching_user() -> None:
    from app.security.dependencies import require_roles

    user = User(role=UserRole.OWNER)
    assert require_roles(UserRole.OWNER)(current_user=user) is user


def test_platform_admin_check_and_gate(db_session) -> None:
    from app.models.platform_admin import PlatformAdmin
    from app.security.dependencies import is_platform_admin, require_platform_admin

    _, user = _org_user(db_session)
    assert is_platform_admin(db_session, user.id) is False
    with pytest.raises(HTTPException) as exc:
        require_platform_admin(current_user=user, db=db_session)
    assert exc.value.status_code == 403

    db_session.add(PlatformAdmin(organization_id=user.organization_id, user_id=user.id))
    db_session.flush()
    assert is_platform_admin(db_session, user.id) is True
    assert require_platform_admin(current_user=user, db=db_session) is user
