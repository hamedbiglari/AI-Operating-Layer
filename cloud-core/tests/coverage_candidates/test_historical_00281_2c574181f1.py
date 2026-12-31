"""Regression coverage for non-admin wallet reservation scoping."""
from __future__ import annotations

from uuid import UUID, uuid4

from app.models.enums import UserRole
from app.models.user import User
from app.security.dependencies import get_current_user
from app.services import billing_service

W = "/api/v1/billing"


def _identity(account):
    return UUID(account["organization"]["id"]), UUID(account["user"]["id"])


def test_reservations_for_non_admin_are_scoped_to_their_own_wallet(
    client, db_session, funded_register_org, monkeypatch
):
    owner = funded_register_org()
    org_id, owner_id = _identity(owner)

    owner_reservation = billing_service.reserve(
        db_session,
        organization_id=org_id,
        user_id=owner_id,
        amount_cents=500,
        reference="regression:owner-reservation",
        idempotency_key=f"regression-owner-{uuid4().hex}",
    )

    owner_response = client.get(
        f"{W}/wallet/reservations", headers=owner["headers"]
    )
    assert owner_response.status_code == 200
    owner_body = owner_response.json()
    assert str(owner_reservation.id) in {
        item["id"] for item in owner_body["items"]
    }

    viewer_email = f"viewer-{uuid4().hex}@example.dev"
    created = client.post(
        "/api/v1/users",
        headers=owner["headers"],
        json={
            "email": viewer_email,
            "name": "Reservation Viewer",
            "password": "supersecret123",
            "role": "viewer",
        },
    )
    assert created.status_code == 201
    viewer_id = UUID(created.json()["id"])

    viewer = db_session.get(User, viewer_id)
    assert viewer is not None
    assert viewer.organization_id == org_id
    assert viewer.role not in (UserRole.OWNER, UserRole.ADMIN)

    monkeypatch.setitem(
        client.app.dependency_overrides,
        get_current_user,
        lambda: viewer,
    )

    viewer_response = client.get(f"{W}/wallet/reservations")
    assert viewer_response.status_code == 200
    viewer_body = viewer_response.json()
    assert viewer_body["total"] == 0
    assert viewer_body["items"] == []
