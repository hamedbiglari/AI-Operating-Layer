from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.coupon import Coupon, CouponRedemption
from app.models.platform_admin import PlatformAdmin
from app.security import rate_limit
from app.services.wallet_finance_service import create_finance_request


COUPONS_URL = '/api/v1/admin/billing/coupons'
START = datetime(2020, 1, 1, tzinfo=timezone.utc)
END = START + timedelta(days=7)


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    # Replace the conftest Redis reset and disable Redis access for these tests.
    monkeypatch.setattr(rate_limit, '_redis_client', lambda: None)


@pytest.fixture
def platform_admin(db_session, register_org):
    account = register_org()
    db_session.add(PlatformAdmin(
        user_id=UUID(account['user']['id']),
        organization_id=UUID(account['organization']['id']),
    ))
    db_session.flush()
    return account


def _coupon_payload():
    return {
        'code': f'TEST-{uuid4().hex.upper()}',
        'name': 'Wallet top-up discount',
        'discount_type': 'percent',
        'discount_value': 15,
        'starts_at': START.isoformat(),
        'ends_at': END.isoformat(),
    }


def _create_coupon(client, headers, payload):
    response = client.post(COUPONS_URL, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    assert response.json()['error'] == {'code': code, 'message': message}


def _assert_list_audit(db, account):
    entries = db.scalars(select(AuditLog).where(
        AuditLog.action == 'coupon.listed',
        AuditLog.user_id == UUID(account['user']['id']),
    )).all()
    assert len(entries) == 1
    assert entries[0].organization_id == UUID(account['organization']['id'])
    assert entries[0].resource_type == 'coupons'
    assert entries[0].resource_id is None


def test_list_coupons_returns_empty_items_and_audits_request(client, db_session, platform_admin):
    response = client.get(COUPONS_URL, headers=platform_admin['headers'])

    assert response.status_code == 200, response.text
    assert response.json() == {'items': []}
    _assert_list_audit(db_session, platform_admin)


def test_list_coupons_orders_rows_and_counts_only_reserved_or_redeemed(
    client, db_session, platform_admin, register_org,
):
    customer = register_org()
    organization_id = UUID(customer['organization']['id'])
    user_id = UUID(customer['user']['id'])
    created_at = START + timedelta(days=1)
    first_id, second_id, third_id = sorted(uuid4() for _ in range(3))
    counted = Coupon(
        id=first_id, code=f'COUNTED-{uuid4().hex[:16].upper()}', name='Counted coupon',
        discount_type='percent', discount_value=15, starts_at=START,
        created_at=created_at, per_user_limit=10,
    )
    released_only = Coupon(
        id=second_id, code=f'RELEASED-{uuid4().hex[:16].upper()}', name='Released coupon',
        discount_type='fixed', discount_value=200, starts_at=START, created_at=created_at,
    )
    unused = Coupon(
        id=third_id, code=f'UNUSED-{uuid4().hex[:16].upper()}', name='Unused coupon',
        discount_type='fixed', discount_value=100, starts_at=START, ends_at=END,
        created_at=START, active=False,
    )
    db_session.add_all([counted, unused, released_only])
    db_session.flush()
    for coupon, status in (
        (counted, 'reserved'), (counted, 'redeemed'), (counted, 'released'),
        (released_only, 'released'),
    ):
        request = create_finance_request(
            db_session, organization_id=organization_id, user_id=user_id,
            request_type='top_up', amount_cents=1000, idempotency_key=uuid4().hex,
            coupon_code=coupon.code,
        )
        redemption = db_session.scalar(select(CouponRedemption).where(
            CouponRedemption.finance_request_id == UUID(str(request['id'])),
        ))
        assert redemption is not None
        redemption.status = status
        if status == 'redeemed':
            redemption.redeemed_at = created_at
        db_session.flush()

    response = client.get(COUPONS_URL, headers=platform_admin['headers'])

    assert response.status_code == 200, response.text
    items = response.json()['items']
    assert [item['id'] for item in items] == [str(second_id), str(first_id), str(third_id)]
    assert [item['code'] for item in items] == [released_only.code, counted.code, unused.code]
    assert [item['redemptions_reserved_or_completed'] for item in items] == [0, 2, 0]
    assert all(item['currency'] == settings.WALLET_CURRENCY for item in items)
    assert items[1]['discount_type'] == 'percent'
    assert items[1]['discount_value'] == 15
    assert items[1]['ends_at'] is None
    assert items[2]['active'] is False
    assert datetime.fromisoformat(items[2]['ends_at'].replace('Z', '+00:00')) == END
    _assert_list_audit(db_session, platform_admin)


def test_list_coupons_rejects_tenant_owner_without_platform_grant(client, register_org):
    response = client.get(COUPONS_URL, headers=register_org()['headers'])

    _assert_error(response, 403, 'FORBIDDEN', 'Platform administrators only')


def test_create_coupon_rejects_normalized_duplicate(client, platform_admin):
    headers = platform_admin['headers']
    payload = _coupon_payload()
    created = _create_coupon(client, headers, payload)
    assert created['code'] == payload['code']

    response = client.post(COUPONS_URL, headers=headers, json={
        **payload, 'code': f" {payload['code'].lower()} ",
    })

    _assert_error(response, 409, 'CONFLICT', 'A discount code with this value already exists.')


def test_create_coupon_rejects_percent_above_limit(client, platform_admin):
    response = client.post(COUPONS_URL, headers=platform_admin['headers'], json={
        **_coupon_payload(), 'discount_value': 96,
    })

    _assert_error(response, 422, 'VALIDATION_ERROR', 'Request validation failed')
    assert any(
        detail['loc'] == ['body']
        and 'Percent discounts must be from 1 to 95 percent.' in detail['msg']
        for detail in response.json()['details']
    )


def test_update_coupon_rejects_unknown_id(client, platform_admin):
    response = client.patch(
        f'{COUPONS_URL}/{uuid4()}', headers=platform_admin['headers'], json={'active': False},
    )

    _assert_error(response, 404, 'NOT_FOUND', 'Discount code not found.')


@pytest.mark.parametrize(('field', 'value'), [('starts_at', END), ('ends_at', START)])
def test_update_coupon_rejects_equal_dates_after_merging_with_saved_schedule(
    client, platform_admin, field, value,
):
    headers = platform_admin['headers']
    coupon = _create_coupon(client, headers, _coupon_payload())

    response = client.patch(
        f"{COUPONS_URL}/{coupon['id']}", headers=headers, json={field: value.isoformat()},
    )

    _assert_error(response, 422, 'VALIDATION_ERROR', 'The end date must be after the start date.')
