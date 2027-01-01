from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.main import app
from app.models.billing_wallet import WalletLedgerEntry
from app.models.platform_admin import PlatformAdmin
from app.models.promotional_credit import PromotionalBudget, PromotionalPosting

PREFIX = "/api/v1/admin/promotions"
BALANCE = "/api/v1/billing/promotional-balance"


def authority(db, account, *, fund=False, grant=False):
    role = PlatformAdmin(user_id=UUID(account["user"]["id"]), organization_id=UUID(account["organization"]["id"]),
                         can_fund_promotions=fund, can_grant_promotions=grant)
    db.add(role)
    db.flush()
    return role


def transfer(amount, **extra):
    return dict(amount_cents=amount, idempotency_key=uuid4().hex, reason="Approved campaign budget", **extra)


def test_permissions_limits_accounting_and_replay(client, db_session, register_org, monkeypatch):
    monkeypatch.setattr(settings, "WALLET_CURRENCY", "TST")
    operator, grantor, recipient, outsider = [register_org() for _ in range(4)]
    authority(db_session, operator, fund=True)
    authority(db_session, grantor, grant=True)
    body = transfer(100)
    grant = transfer(70, organization_id=recipient["organization"]["id"], user_id=recipient["user"]["id"])
    cash_before = db_session.scalar(select(func.count()).select_from(WalletLedgerEntry))
    def send(route, who, data):
        return client.post(PREFIX + route, headers=who["headers"], json=data)
    assert send("/funding", recipient, body).status_code == 403
    assert send("/funding", grantor, body).status_code == 403
    assert send("/grants", operator, grant).status_code == 403
    assert send("/grants", grantor, grant).status_code == 409
    assert send("/funding", operator, {**body, "reason": " " * 12}).status_code == 422
    funded = send("/funding", operator, body)
    assert funded.status_code == 200, funded.text
    funding_path = PREFIX + "/postings/" + funded.json()["posting_id"]
    entries = client.get(funding_path, headers=operator["headers"]).json()["entries"]
    assert [entry["account"] for entry in entries] == ["authorized_promotional_budget", "platform_promotional_wallet"]
    assert [entry["amount_cents"] for entry in entries] == [-100, 100]
    assert send("/funding", operator, body).json()["posting_id"] == funded.json()["posting_id"]
    for change in ({"amount_cents": 101}, {"reason": "A different campaign"}):
        conflict = send("/funding", operator, {**body, **change})
        assert conflict.status_code == 409
        assert conflict.json()["error"] == {
            "code": "CONFLICT", "message": "Idempotency key already used for a different posting.",
        }
    assert send("/grants", grantor, {**grant, "organization_id": outsider["organization"]["id"]}).status_code == 404
    done = send("/grants", grantor, grant)
    assert done.status_code == 200, done.text
    path = PREFIX + "/postings/" + done.json()["posting_id"]
    assert client.get(path, headers=outsider["headers"]).status_code == 403
    missing_path = f"{PREFIX}/postings/{uuid4()}"
    assert client.get(missing_path, headers=outsider["headers"]).status_code == 403
    missing = client.get(missing_path, headers=operator["headers"])
    assert missing.status_code == 404
    assert missing.json() == {
        "error": {"code": "NOT_FOUND", "message": "Promotional posting not found."},
        "request_id": missing.headers["x-request-id"],
    }
    journal = client.get(path, headers=operator["headers"]).json()["entries"]
    assert journal[0] == {"account": "platform_promotional_wallet", "amount_cents": -70}
    assert journal[1] == {"account": "recipient_promotional_wallet", "amount_cents": 70,
                          "user_id": recipient["user"]["id"], "organization_id": recipient["organization"]["id"]}
    assert send("/grants", grantor, grant).json() == {"posting_id": done.json()["posting_id"], "idempotent_replay": True}
    assert send("/grants", grantor, {**grant, "reason": "Different campaign reason"}).status_code == 409
    assert send("/grants", grantor, {**grant, "idempotency_key": uuid4().hex}).status_code == 409
    assert client.get(BALANCE, headers=recipient["headers"]).json() == {
        "currency": "TST", "promotional_cents": 70, "withdrawable_cents": 0}
    assert client.get(BALANCE, headers=outsider["headers"]).json()["promotional_cents"] == 0
    assert client.get(PREFIX + "/reconciliation", headers=recipient["headers"]).status_code == 403
    assert client.get(PREFIX + "/reconciliation", headers=operator["headers"]).json() == {
        "currency": "TST", "available_cents": 30, "funded_cents": 100, "granted_cents": 70, "reconciled": True}
    postings = db_session.scalars(select(PromotionalPosting).where(PromotionalPosting.currency == "TST")).all()
    assert {(p.kind, p.amount, str(p.actor_id), p.reason) for p in postings} == {
        ("fund", 100, operator["user"]["id"], body["reason"]), ("grant", 70, grantor["user"]["id"], grant["reason"])}
    assert db_session.scalar(select(func.count()).select_from(WalletLedgerEntry)) == cash_before
    from app.services.wallet_finance_service import create_finance_request
    with pytest.raises(HTTPException) as insufficient:
        create_finance_request(db_session, organization_id=UUID(recipient["organization"]["id"]),
                               user_id=UUID(recipient["user"]["id"]), request_type="withdrawal",
                               amount_cents=70, idempotency_key="promo-cannot-withdraw")
    assert insufficient.value.status_code == 402



def test_database_rejects_mutation_and_rolls_back_both_sides(client, db_session, register_org, monkeypatch):
    monkeypatch.setattr(settings, "WALLET_CURRENCY", "RBK")
    actor = register_org()
    authority(db_session, actor, fund=True)
    funded = client.post(PREFIX + "/funding", headers=actor["headers"], json=transfer(12))
    assert funded.status_code == 200, funded.text
    with pytest.raises(DBAPIError, match="immutable"):
        with db_session.begin_nested():
            db_session.execute(text("UPDATE promotional_postings SET reason='replacement' WHERE id=:id"),
                               {"id": funded.json()["posting_id"]})
    with pytest.raises(RuntimeError, match="abort transaction"):
        with db_session.begin_nested():
            db_session.add(PromotionalPosting(currency="RBK", kind="grant", amount=10,
                           reason="Rollback proof", idempotency_key=uuid4().hex, actor_id=UUID(actor["user"]["id"]),
                           organization_id=UUID(actor["organization"]["id"]), user_id=UUID(actor["user"]["id"])))
            db_session.flush()
            assert db_session.scalar(select(PromotionalBudget.available).where(PromotionalBudget.currency == "RBK")) == 2
            raise RuntimeError("abort transaction")
    result = client.get(PREFIX + "/reconciliation", headers=actor["headers"]).json()
    assert result["available_cents"] == 12 and result["granted_cents"] == 0 and result["reconciled"]


def test_concurrent_grants_cannot_spend_same_budget(db_engine, monkeypatch):
    monkeypatch.setattr(settings, "WALLET_CURRENCY", "RCE")
    with TestClient(app) as api:
        response = api.post("/api/v1/auth/register-organization", json={
            "organization_name": "Promotional concurrency", "owner_email": f"promo-{uuid4().hex}@example.dev",
            "owner_name": "Test", "owner_password": "isolated test password"})
        assert response.status_code == 201, response.text
        account = response.json()
        headers = {"Authorization": "Bearer " + account["token"]["access_token"]}
        with Session(db_engine) as db:
            authority(db, account, fund=True, grant=True)
            db.commit()
        assert api.post(PREFIX + "/funding", headers=headers, json=transfer(100)).status_code == 200
        balance = api.get(PREFIX + "/reconciliation", headers=headers).json()["available_cents"]
        gate = Barrier(2)
        def grant(key):
            with TestClient(app) as worker:
                gate.wait(timeout=10)
                return worker.post(PREFIX + "/grants", headers=headers, json={
                    **transfer(balance), "idempotency_key": key, "user_id": account["user"]["id"],
                    "organization_id": account["organization"]["id"]}).status_code
        with ThreadPoolExecutor(max_workers=2) as threads:
            assert sorted(threads.map(grant, [uuid4().hex, uuid4().hex])) == [200, 409]
        status = api.get(PREFIX + "/reconciliation", headers=headers).json()
        assert status["available_cents"] == 0 and status["reconciled"]
