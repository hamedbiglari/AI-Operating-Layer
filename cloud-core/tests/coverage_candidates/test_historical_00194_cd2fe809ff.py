"""Regression coverage for billing finance-request listing permissions."""
from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.billing import finance_requests
from app.models.enums import UserRole
from app.models.user import User
from app.services import wallet_finance_service as finance_svc


def _page(limit: int = 20, offset: int = 0) -> SimpleNamespace:
    return SimpleNamespace(limit=limit, offset=offset)


def _load_user(db_session, user_id: UUID) -> User:
    user = db_session.execute(select(User).where(User.id == user_id)).scalar_one()
    assert user.id == user_id
    return user


def _create_viewer(client, owner: dict) -> UUID:
    response = client.post(
        "/api/v1/users",
        headers=owner["headers"],
        json={
            "email": f"finance-viewer-{uuid4().hex}@example.dev",
            "name": "Finance Viewer",
            "password": "supersecret123",
            "role": "viewer",
        },
    )
    assert response.status_code == 201
    return UUID(response.json()["id"])


def test_finance_requests_owner_can_include_organization(client, db_session, register_org):
    owner = register_org()
    owner_user = _load_user(db_session, UUID(owner["user"]["id"]))

    assert owner_user.role in (UserRole.OWNER, UserRole.ADMIN)

    result = finance_requests(
        p=_page(limit=17, offset=3),
        include_organization=True,
        user=owner_user,
        db=db_session,
    )
    expected = finance_svc.list_finance_requests(
        db_session,
        organization_id=owner_user.organization_id,
        user_id=owner_user.id,
        include_organization=True,
        limit=17,
        offset=3,
    )

    assert isinstance(result, dict)
    assert result == expected


def test_finance_requests_non_manager_cannot_include_organization(client, db_session, register_org):
    owner = register_org()
    viewer = _load_user(db_session, _create_viewer(client, owner))

    assert viewer.role == UserRole.VIEWER

    with pytest.raises(HTTPException) as exc_info:
        finance_requests(
            p=_page(),
            include_organization=True,
            user=viewer,
            db=db_session,
        )

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == (
        "Only account owners and admins can review organization finance requests."
    )


def test_finance_requests_non_manager_can_list_personal_requests(client, db_session, register_org):
    owner = register_org()
    viewer = _load_user(db_session, _create_viewer(client, owner))

    result = finance_requests(
        p=_page(limit=11, offset=2),
        include_organization=False,
        user=viewer,
        db=db_session,
    )
    expected = finance_svc.list_finance_requests(
        db_session,
        organization_id=viewer.organization_id,
        user_id=viewer.id,
        include_organization=False,
        limit=11,
        offset=2,
    )

    assert isinstance(result, dict)
    assert result == expected
