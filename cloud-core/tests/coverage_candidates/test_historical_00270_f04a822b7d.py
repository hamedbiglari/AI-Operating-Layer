"""Regression tests for app.services.user_service.update_user."""

from uuid import UUID

from app.models.enums import UserRole, UserStatus
from app.models.user import User
from app.services.user_service import update_user


def _registered_user(db_session, register_org):
    org = register_org()
    user = db_session.get(User, UUID(org["user"]["id"]))
    assert user is not None
    return org, user


def test_update_user_applies_name_and_leaves_omitted_fields_unchanged(
    db_session, register_org
) -> None:
    org, user = _registered_user(db_session, register_org)
    original_role = user.role
    original_status = user.status

    updated = update_user(
        db_session,
        user=user,
        name="Renamed Teammate",
        role=None,
        status=None,
        actor_user_id=UUID(org["user"]["id"]),
    )

    assert updated is user
    assert updated.name == "Renamed Teammate"
    assert updated.role == original_role
    assert updated.status == original_status

    db_session.expire_all()
    reloaded = db_session.get(User, user.id)
    assert reloaded is not None
    assert reloaded.name == "Renamed Teammate"
    assert reloaded.role == original_role
    assert reloaded.status == original_status


def test_update_user_applies_role_without_touching_name_or_status(
    db_session, register_org
) -> None:
    org, user = _registered_user(db_session, register_org)
    original_name = user.name
    original_status = user.status
    new_role = next(role for role in UserRole if role != user.role)

    updated = update_user(
        db_session,
        user=user,
        name=None,
        role=new_role,
        status=None,
        actor_user_id=UUID(org["user"]["id"]),
    )

    assert updated.name == original_name
    assert updated.role == new_role
    assert updated.status == original_status

    db_session.expire_all()
    reloaded = db_session.get(User, user.id)
    assert reloaded is not None
    assert reloaded.name == original_name
    assert reloaded.role == new_role
    assert reloaded.status == original_status


def test_update_user_applies_status_without_touching_name_or_role(
    db_session, register_org
) -> None:
    org, user = _registered_user(db_session, register_org)
    original_name = user.name
    original_role = user.role
    new_status = next(
        (status for status in UserStatus if status != user.status),
        user.status,
    )

    updated = update_user(
        db_session,
        user=user,
        name=None,
        role=None,
        status=new_status,
        actor_user_id=UUID(org["user"]["id"]),
    )

    assert updated.name == original_name
    assert updated.role == original_role
    assert updated.status == new_status

    db_session.expire_all()
    reloaded = db_session.get(User, user.id)
    assert reloaded is not None
    assert reloaded.name == original_name
    assert reloaded.role == original_role
    assert reloaded.status == new_status
