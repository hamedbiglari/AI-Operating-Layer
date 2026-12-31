"""Regression coverage for GET /api/v1/billing/wallet/renewal."""
from __future__ import annotations

from uuid import UUID

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from app.services import wallet_finance_service as finance_svc

WALLET_RENEWAL_URL = "/api/v1/billing/wallet/renewal"


def test_renewal_plan_uses_authenticated_user_tenant(
    client: TestClient,
    register_org,
    db_session,
) -> None:
    account = register_org()
    organization_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])

    response = client.get(WALLET_RENEWAL_URL, headers=account["headers"])

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, dict)

    expected = finance_svc.get_renewal_plan(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
    )
    assert body == jsonable_encoder(expected)
