"""Behavioral coverage for wallet requests, renewals, and durable notifications."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.billing_wallet import WalletLedgerEntry, WalletReservation
from app.models.wallet_finance import WalletFinanceRequest, WalletNotification, WalletRenewalPlan
from app.services import billing_service, wallet_finance_service as finance


def _identity(account):
    return UUID(account["organization"]["id"]), UUID(account["user"]["id"])


def test_wallet_request_api_preserves_scope_idempotency_and_balance(client, db_session, register_org):
    account, other = register_org(), register_org()
    org_id, _ = _identity(account)
    headers = account["headers"]
    billing = "/api/v1/billing/wallet"
    payload = {"amount_cents": 1250, "idempotency_key": "api-topup-request-001"}
    opened = client.post(f"{billing}/top-up-requests", headers=headers, json=payload)
    assert opened.status_code == 201, opened.text
    entry = opened.json()
    assert entry["status"] == "pending" and entry["amount_cents"] == payload["amount_cents"]
    again = client.post(f"{billing}/top-up-requests", headers=headers, json=payload)
    assert again.status_code == 201 and again.json()["id"] == entry["id"]
    conflict = client.post(f"{billing}/top-up-requests", headers=headers, json={**payload, "amount_cents": 1300})
    assert conflict.status_code == 409, conflict.text

    route = f"{billing}/finance-requests/{entry['id']}"
    assert client.post(route + "/cancel", headers=other["headers"]).status_code == 404
    assert client.post(route + "/review", headers=other["headers"], json={"action": "reject"}).status_code == 404
    cancelled = client.post(route + "/cancel", headers=headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    newer = client.post(f"{billing}/top-up-requests", headers=headers,
                        json={**payload, "idempotency_key": "api-topup-request-002"})
    assert newer.status_code == 201, newer.text
    reviewed = client.post(f"{billing}/finance-requests/{newer.json()['id']}/review", headers=headers,
                           json={"action": "reject", "note": "The payer withdrew the request"})
    assert reviewed.status_code == 200 and reviewed.json()["status"] == "rejected", reviewed.text
    assert db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == org_id, WalletLedgerEntry.entry_type == "payment_captured",
    )).all() == []

    notices = client.get(f"{billing}/notifications", headers=headers)
    assert notices.status_code == 200 and notices.json()["total"] >= 2
    notification_id = notices.json()["items"][0]["id"]
    notification = f"{billing}/notifications/{notification_id}/read"
    assert client.post(notification, headers=other["headers"]).status_code == 404
    read = client.post(notification, headers=headers)
    assert read.status_code == 200 and read.json()["read_at"]
    assert client.post(notification, headers=headers).json()["read_at"] == read.json()["read_at"]


def test_finance_request_idempotency_scope_notifications_and_read_access(db_session, register_org):
    account, other = register_org(), register_org()
    org_id, user_id = _identity(account)
    other_org, other_user = _identity(other)
    request = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
        amount_cents=1250, idempotency_key="topup-request-001", customer_note="  add funds  ",
    )
    assert request["status"] == "pending" and request["customer_note"] == "add funds"
    assert finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
        amount_cents=1250, idempotency_key="topup-request-001",
    )["id"] == request["id"]
    with pytest.raises(HTTPException) as conflict:
        finance.create_finance_request(
            db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
            amount_cents=1251, idempotency_key="topup-request-001",
        )
    assert conflict.value.status_code == 409
    with pytest.raises(HTTPException) as hidden:
        finance.create_finance_request(
            db_session, organization_id=org_id, user_id=other_user, request_type="top_up",
            amount_cents=1250, idempotency_key="topup-request-001",
        )
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as invalid:
        finance.create_finance_request(
            db_session, organization_id=org_id, user_id=user_id, request_type="bogus",
            amount_cents=1250, idempotency_key="topup-request-002",
        )
    assert invalid.value.status_code == 422

    own = finance.list_finance_requests(
        db_session, organization_id=org_id, user_id=user_id, include_organization=False, limit=20, offset=0,
    )
    assert own["total"] == 1 and own["items"][0]["id"] == request["id"]
    assert finance.list_finance_requests(
        db_session, organization_id=other_org, user_id=other_user, include_organization=True, limit=20, offset=0,
    )["total"] == 0
    notices = finance.list_notifications(
        db_session, organization_id=org_id, user_id=user_id, limit=20, offset=0,
    )
    assert notices["total"] == 1 and notices["items"][0]["email_state"] == "queued"
    notice_id = UUID(str(notices["items"][0]["id"]))
    with pytest.raises(HTTPException) as denied:
        finance.mark_notification_read(
            db_session, organization_id=other_org, user_id=other_user, notification_id=notice_id,
        )
    assert denied.value.status_code == 404
    marked = finance.mark_notification_read(
        db_session, organization_id=org_id, user_id=user_id, notification_id=notice_id,
    )
    assert marked["read_at"] is not None
    assert finance.mark_notification_read(
        db_session, organization_id=org_id, user_id=user_id, notification_id=notice_id,
    )["read_at"] == marked["read_at"]


def test_withdrawal_without_funds_and_misapplied_coupon_fail_without_reservations(db_session, register_org):
    account = register_org()
    org_id, user_id = _identity(account)
    with pytest.raises(HTTPException) as coupon_kind:
        finance.create_finance_request(
            db_session, organization_id=org_id, user_id=user_id, request_type="withdrawal",
            amount_cents=500, idempotency_key="withdraw-coupon-001", coupon_code="SAVE10",
        )
    assert coupon_kind.value.status_code == 422

    with pytest.raises(HTTPException) as bad_key:
        finance.create_finance_request(
            db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
            amount_cents=500, idempotency_key="short",
        )
    assert bad_key.value.status_code == 422

    with pytest.raises(HTTPException) as insufficient:
        finance.create_finance_request(
            db_session, organization_id=org_id, user_id=user_id, request_type="withdrawal",
            amount_cents=500, idempotency_key="withdraw-no-funds-001",
        )
    assert insufficient.value.status_code == 402
    assert db_session.scalars(select(WalletReservation).where(
        WalletReservation.organization_id == org_id,
    )).all() == []
    assert db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == org_id,
    )).all() == []


def test_wallet_notifications_deduplicate_and_report_delivery_states(db_session, register_org):
    account = register_org()
    org_id, user_id = _identity(account)
    event = {
        "organization_id": org_id, "user_id": user_id, "request_id": None,
        "notification_type": "wallet_request_received", "title": "Request received",
        "body": "Your request is waiting for review.", "idempotency_key": "notice-once-001",
    }
    first = finance._notify(db_session, **event)
    replay = finance._notify(db_session, **event)
    assert replay.id == first.id
    assert db_session.scalars(select(WalletNotification).where(
        WalletNotification.organization_id == org_id,
        WalletNotification.idempotency_key == event["idempotency_key"],
    )).all() == [first]

    first.email_error = "SMTP is not configured"
    assert finance.list_notifications(db_session, organization_id=org_id, user_id=user_id,
                                      limit=10, offset=0)["items"][0]["email_state"] == "not_configured"
    first.email_error = "temporary SMTP failure"
    assert finance.list_notifications(db_session, organization_id=org_id, user_id=user_id,
                                      limit=10, offset=0)["items"][0]["email_state"] == "retrying"
    first.email_error = None
    first.email_sent_at = datetime.now(timezone.utc)
    assert finance.list_notifications(db_session, organization_id=org_id, user_id=user_id,
                                      limit=10, offset=0)["items"][0]["email_state"] == "sent"


def test_withdrawal_hold_is_released_on_cancel_and_settled_on_approval(db_session, funded_register_org):
    account = funded_register_org()
    org_id, user_id = _identity(account)
    wallet = billing_service.wallet(db_session, org_id, user_id)
    before = billing_service.balances(db_session, wallet)["available_cents"]
    pending = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="withdrawal",
        amount_cents=1200, idempotency_key="withdraw-cancel-001",
    )
    reservation = db_session.scalar(select(WalletReservation).where(
        WalletReservation.id == db_session.get(WalletFinanceRequest, UUID(str(pending["id"]))).reservation_id,
    ))
    assert reservation.status == "held"
    cancelled = finance.cancel_finance_request(
        db_session, organization_id=org_id, user_id=user_id,
        request_id=UUID(str(pending["id"])), can_manage_all=False,
    )
    assert cancelled["status"] == "cancelled" and reservation.status == "released"
    assert billing_service.balances(db_session, wallet)["available_cents"] == before

    approved = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="withdrawal",
        amount_cents=900, idempotency_key="withdraw-approve-001",
    )
    result = finance.review_finance_request(
        db_session, organization_id=org_id, actor_user_id=user_id,
        request_id=UUID(str(approved["id"])), action="complete", external_reference="BANK-REF-9", note="checked",
    )
    assert result["status"] == "completed" and result["external_reference"] == "BANK-REF-9"
    ledger = db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == org_id,
        WalletLedgerEntry.reference == "BANK-REF-9",
    )).all()
    assert [(row.entry_type, row.amount_cents) for row in ledger] == [("withdrawal", -900)]
    with pytest.raises(HTTPException) as replay:
        finance.review_finance_request(
            db_session, organization_id=org_id, actor_user_id=user_id,
            request_id=UUID(str(approved["id"])), action="reject", external_reference=None, note=None,
        )
    assert replay.value.status_code == 409


def test_finance_review_rejects_bad_reference_and_releases_withdrawal(db_session, funded_register_org):
    account = funded_register_org()
    org_id, user_id = _identity(account)
    request = finance.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="withdrawal",
        amount_cents=1000, idempotency_key="withdraw-reject-001",
    )
    with pytest.raises(HTTPException) as missing:
        finance.review_finance_request(
            db_session, organization_id=org_id, actor_user_id=user_id,
            request_id=UUID(str(request["id"])), action="complete", external_reference="  ", note=None,
        )
    assert missing.value.status_code == 422
    rejected = finance.review_finance_request(
        db_session, organization_id=org_id, actor_user_id=user_id,
        request_id=UUID(str(request["id"])), action="reject", external_reference=None, note="  not approved  ",
    )
    assert rejected["status"] == "rejected" and rejected["processing_note"] == "not approved"
    hold = db_session.scalar(select(WalletReservation).where(WalletReservation.id ==
        db_session.get(WalletFinanceRequest, UUID(str(request["id"]))).reservation_id))
    assert hold.status == "released"


def test_renewal_plan_due_notice_is_idempotent_and_advances_month(db_session, register_org, monkeypatch):
    account = register_org()
    org_id, user_id = _identity(account)
    plan = finance.save_renewal_plan(
        db_session, organization_id=org_id, user_id=user_id, enabled=True,
        amount_cents=2500, renewal_day=28, notice_days=5,
    )
    assert plan["enabled"] and plan["renewal_day"] == 28 and plan["next_due_at"].tzinfo is not None
    with pytest.raises(HTTPException) as bounds:
        finance.save_renewal_plan(
            db_session, organization_id=org_id, user_id=user_id, enabled=True,
            amount_cents=2500, renewal_day=29, notice_days=5,
        )
    assert bounds.value.status_code == 422

    due = datetime(2026, 12, 20, tzinfo=timezone.utc)
    db_session.query(WalletRenewalPlan).filter_by(organization_id=org_id, user_id=user_id).update(
        {WalletRenewalPlan.next_due_at: due}
    )
    monkeypatch.setattr(finance, "_now", lambda: datetime(2026, 12, 16, tzinfo=timezone.utc))
    first = finance.check_renewal_notice(db_session, organization_id=org_id, user_id=user_id)
    second = finance.check_renewal_notice(db_session, organization_id=org_id, user_id=user_id)
    assert first["notice_due"] and second["notice_due"]
    assert first["request"]["id"] == second["request"]["id"]
    row = db_session.get(WalletFinanceRequest, UUID(str(first["request"]["id"])))
    completed = finance.review_finance_request(
        db_session, organization_id=org_id, actor_user_id=user_id, request_id=row.id,
        action="complete", external_reference="RENEW-2026-12", note=None,
    )
    assert completed["status"] == "completed"
    db_session.refresh(db_session.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == org_id, WalletRenewalPlan.user_id == user_id,
    )))
    saved = db_session.scalar(select(WalletRenewalPlan).where(
        WalletRenewalPlan.organization_id == org_id, WalletRenewalPlan.user_id == user_id,
    ))
    assert saved.next_due_at == datetime(2027, 1, 28, tzinfo=timezone.utc)


def test_renewal_helpers_handle_year_boundary_and_payment_instructions(monkeypatch):
    now = datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)
    assert finance._next_due(now, 1) == datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert finance._next_due_after(datetime(2026, 12, 1, tzinfo=timezone.utc), 15) == datetime(
        2027, 1, 15, tzinfo=timezone.utc,
    )
    monkeypatch.setattr(finance.settings, "WALLET_MANUAL_PAYMENT_INSTRUCTIONS", " ")
    assert finance.payment_instructions() == {
        "available": False, "instructions": None,
        "confirmation": "Credits are added only after an authorized operator verifies the external payment reference.",
    }
    monkeypatch.setattr(finance.settings, "WALLET_MANUAL_PAYMENT_INSTRUCTIONS", "Pay using invoice reference.")
    assert finance.payment_instructions()["available"] is True
