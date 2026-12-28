from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import text

from app.models.billing_wallet import Wallet
from app.models.organization import Organization
from app.models.platform_admin import PlatformAdmin
from app.models.user import User
from app.models.wallet_finance import WalletFinanceRequest


A = "/api/v1/admin"


def _uuid(value):
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _value_for_column(column):
    try:
        py_type = column.type.python_type
    except (AttributeError, NotImplementedError):
        py_type = str
    if py_type is uuid.UUID:
        return uuid.uuid4()
    if py_type is bool:
        return False
    if py_type is int:
        return 0
    if py_type is float:
        return 0.0
    if py_type is Decimal:
        return Decimal("0")
    if py_type is datetime:
        return datetime.now(timezone.utc)
    if py_type is dict:
        return {}
    if py_type is list:
        return []
    if py_type is bytes:
        return b""
    return "test"


def _build(model, **overrides):
    values = dict(overrides)
    for column in model.__table__.columns:
        if column.name in values:
            continue
        if column.default is not None or column.server_default is not None:
            continue
        if column.nullable and not column.primary_key:
            continue
        values[column.name] = _value_for_column(column)
    return model(**values)


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=_uuid(account["user"]["id"]),
        organization_id=_uuid(account["organization"]["id"]),
    ))
    db.flush()


def _wallet_for(db, organization_id):
    wallet = _build(Wallet, organization_id=organization_id, currency="USD")
    db.add(wallet)
    db.flush()
    return wallet


def _finance_request(db, organization, wallet, requester, **overrides):
    values = {
        "organization_id": _uuid(organization["organization"]["id"]),
        "wallet_id": wallet.id,
        "requested_by_user_id": _uuid(requester["user"]["id"]) if requester else None,
        "request_type": "top_up",
        "status": "pending",
        "amount_cents": 1000,
        "payment_amount_cents": 1000,
        "discount_cents": 0,
        "currency": "USD",
        "public_reference": f"FIN-{uuid.uuid4().hex[:12]}",
        "billing_period": "monthly",
    }
    values.update(overrides)
    request = _build(WalletFinanceRequest, **values)
    db.add(request)
    db.flush()
    return request


def test_list_platform_finance_requests_filters_projects_and_audits(client, db_session, register_org):
    operator = register_org()
    org_a = register_org()
    org_b = register_org()
    org_c = register_org()
    _grant(db_session, operator)

    org_a_id = _uuid(org_a["organization"]["id"])
    org_b_id = _uuid(org_b["organization"]["id"])
    org_c_id = _uuid(org_c["organization"]["id"])
    user_a = db_session.get(User, _uuid(org_a["user"]["id"]))
    assert user_a is not None

    suffix = uuid.uuid4().hex[:8]
    org_a_row = db_session.get(Organization, org_a_id)
    org_b_row = db_session.get(Organization, org_b_id)
    org_c_row = db_session.get(Organization, org_c_id)
    assert org_a_row is not None and org_b_row is not None and org_c_row is not None
    org_a_row.name = f"Alpha Finance {suffix}"
    org_a_row.slug = f"alpha-finance-{suffix}"
    org_b_row.name = f"Beta Finance {suffix}"
    org_b_row.slug = f"beta-finance-{suffix}"
    org_c_row.name = f"Gamma Finance {suffix}"
    org_c_row.slug = f"gamma-finance-{suffix}"
    db_session.flush()

    wallet_a = _wallet_for(db_session, org_a_id)
    wallet_b = _wallet_for(db_session, org_b_id)
    wallet_c = _wallet_for(db_session, org_c_id)

    now = datetime.now(timezone.utc)
    request_a = _finance_request(
        db_session, org_a, wallet_a, org_a,
        request_type="top_up", status="pending",
        public_reference=f"FIN-ALPHA-{suffix}",
        created_at=now - timedelta(minutes=3),
    )
    request_b = _finance_request(
        db_session, org_b, wallet_b, org_b,
        request_type="withdrawal", status="completed",
        public_reference=f"FIN-BETA-{suffix}",
        created_at=now - timedelta(minutes=2),
    )
    request_c = _finance_request(
        db_session, org_c, wallet_c, None,
        request_type="renewal", status="rejected",
        public_reference=f"FIN-GAMMA-{suffix}",
        created_at=now - timedelta(minutes=1),
    )

    assert client.get(
        f"{A}/billing/finance-requests", headers=org_a["headers"]
    ).status_code == 403

    response = client.get(
        f"{A}/billing/finance-requests", headers=operator["headers"]
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 3
    assert payload["offset"] == 0
    assert len(payload["items"]) == 3
    assert [item["public_reference"] for item in payload["items"]] == [
        request_c.public_reference,
        request_b.public_reference,
        request_a.public_reference,
    ]

    by_reference = {item["public_reference"]: item for item in payload["items"]}
    projected = by_reference[request_a.public_reference]
    assert projected["organization_name"] == org_a_row.name
    assert projected["organization_slug"] == org_a_row.slug
    assert projected["requester_email"] == user_a.email
    assert projected["request_type"] == "top_up"
    assert projected["status"] == "pending"
    assert by_reference[request_c.public_reference]["requester_email"] is None

    pending = client.get(
        f"{A}/billing/finance-requests",
        headers=operator["headers"],
        params={"status": "pending"},
    )
    assert pending.status_code == 200
    assert pending.json()["total"] == 1
    assert [item["public_reference"] for item in pending.json()["items"]] == [
        request_a.public_reference
    ]

    withdrawals = client.get(
        f"{A}/billing/finance-requests",
        headers=operator["headers"],
        params={"request_type": "withdrawal"},
    )
    assert withdrawals.status_code == 200
    assert withdrawals.json()["total"] == 1
    assert [item["public_reference"] for item in withdrawals.json()["items"]] == [
        request_b.public_reference
    ]

    combined = client.get(
        f"{A}/billing/finance-requests",
        headers=operator["headers"],
        params={"status": "completed", "request_type": "withdrawal"},
    )
    assert combined.status_code == 200
    assert combined.json()["total"] == 1
    assert combined.json()["items"][0]["public_reference"] == request_b.public_reference

    page = client.get(
        f"{A}/billing/finance-requests",
        headers=operator["headers"],
        params={"limit": 1, "offset": 1},
    )
    assert page.status_code == 200
    assert page.json()["total"] == 3
    assert page.json()["limit"] == 1
    assert page.json()["offset"] == 1
    assert [item["public_reference"] for item in page.json()["items"]] == [
        request_b.public_reference
    ]

    matching_queries = [
        f"Alpha Finance {suffix}",
        f"alpha-finance-{suffix}",
        str(org_a_id),
        str(request_a.id),
        f"ALPHA-{suffix}",
        user_a.email,
        f"  ALPHA-{suffix}  ",
    ]
    for query in matching_queries:
        filtered = client.get(
            f"{A}/billing/finance-requests",
            headers=operator["headers"],
            params={"q": query},
        )
        assert filtered.status_code == 200, query
        assert filtered.json()["total"] == 1, query
        assert [item["public_reference"] for item in filtered.json()["items"]] == [
            request_a.public_reference
        ]

    empty = client.get(
        f"{A}/billing/finance-requests",
        headers=operator["headers"],
        params={"q": "no-such-finance-request"},
    )
    assert empty.status_code == 200
    assert empty.json()["total"] == 0
    assert empty.json()["items"] == []

    audit_count = db_session.execute(
        text(
            "SELECT COUNT(*) FROM audit_logs "
            "WHERE action = :action AND resource_type = :resource_type"
        ),
        {
            "action": "platform_billing.finance_requests_read",
            "resource_type": "platform_billing",
        },
    ).scalar_one()
    assert audit_count >= 1
