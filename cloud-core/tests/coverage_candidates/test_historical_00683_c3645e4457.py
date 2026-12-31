"""Regression coverage for the wallet renewal check endpoint."""
from __future__ import annotations

from uuid import UUID

from app.models.user import User
from app.services import wallet_finance_service as finance_svc

W = "/api/v1/billing"


def test_check_wallet_renewal_uses_authenticated_tenant_and_user(
    client, db_session, register_org, monkeypatch
):
    account = register_org()
    organization_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])

    db_user = db_session.get(User, user_id)
    assert db_user is not None
    assert db_user.organization_id == organization_id

    calls = []
    original = finance_svc.check_renewal_notice

    def recording_check_renewal_notice(db, *, organization_id, user_id):
        observed_user = db.get(User, user_id)
        calls.append((organization_id, user_id, observed_user is not None))
        return original(db, organization_id=organization_id, user_id=user_id)

    monkeypatch.setattr(
        finance_svc,
        "check_renewal_notice",
        recording_check_renewal_notice,
    )

    response = client.post(
        f"{W}/wallet/renewal/check",
        headers=account["headers"],
    )
    assert response.status_code == 200
    assert isinstance(response.json(), dict)
    assert calls == [(organization_id, user_id, True)]

    replay = client.post(
        f"{W}/wallet/renewal/check",
        headers=account["headers"],
    )
    assert replay.status_code == 200
    assert isinstance(replay.json(), dict)
    assert calls == [
        (organization_id, user_id, True),
        (organization_id, user_id, True),
    ]
