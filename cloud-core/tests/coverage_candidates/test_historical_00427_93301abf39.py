"""Regression coverage for the admin user lookup helper."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

import app.api.v1.admin as admin_api
from app.models.user import User


def test_target_returns_the_matching_user(db_session, register_org):
    account = register_org()
    user_id = uuid.UUID(account["user"]["id"])

    user = admin_api._target(db_session, user_id)

    assert isinstance(user, User)
    assert user.id == user_id


def test_target_raises_404_for_a_missing_user(db_session):
    missing_user_id = uuid.uuid4()

    with pytest.raises(HTTPException) as exc_info:
        admin_api._target(db_session, missing_user_id)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "User not found."
