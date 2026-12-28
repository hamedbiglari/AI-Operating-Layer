from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.coupon import Coupon
from app.models.platform_admin import PlatformAdmin
from app.services.auth_service import register_organization
from tests.conftest import bearer_header


COUPONS = '/api/v1/admin/billing/coupons'
START = datetime(2030, 1, 1, tzinfo=timezone.utc)
END = START + timedelta(days=7)


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    # Override the Redis-backed reset fixture. These tests bypass sign-in endpoints.
    return None


@pytest.fixture
def platform_admin(db_session):
    suffix = uuid4().hex
    organization, owner = register_organization(
        db_session,
        organization_name=f'Coupon regression {suffix}',
        owner_email=f'coupon-{suffix}@example.dev',
        owner_name='Coupon administrator',
        owner_password=None,
    )
    db_session.add(PlatformAdmin(user_id=owner.id, organization_id=organization.id))
    db_session.flush()
    headers = bearer_header(
        user_id=str(owner.id), organization_id=str(organization.id), role='owner'
    )
    return headers, organization.id, owner.id


@pytest.fixture
def coupon_payload():
    return {
        'code': f'SAVE-{uuid4().hex}',
        'name': 'Scheduled discount',
        'discount_type': 'percent',
        'discount_value': 20,
        'starts_at': START.isoformat(),
        'ends_at': END.isoformat(),
        'max_redemptions': 12,
        'per_user_limit': 2,
    }


@pytest.fixture
def saved_coupon(client, platform_admin, coupon_payload):
    response = client.post(COUPONS, headers=platform_admin[0], json=coupon_payload)
    assert response.status_code == 201, response.text
    return response.json()


def _update_audits(db, coupon_id):
    return db.scalars(
        select(AuditLog).where(
            AuditLog.action == 'coupon.updated', AuditLog.resource_id == coupon_id
        )
    ).all()


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    assert response.json()['error'] == {'code': code, 'message': message}


def test_create_coupon_rejects_normalized_duplicate(
    client, db_session, platform_admin, coupon_payload, saved_coupon
):
    duplicate = {**coupon_payload, 'code': f' {saved_coupon["code"].lower()} '}
    response = client.post(COUPONS, headers=platform_admin[0], json=duplicate)
    _assert_error(response, 409, 'CONFLICT', 'A discount code with this value already exists.')
    ids = db_session.scalars(select(Coupon.id).where(Coupon.code == saved_coupon['code'])).all()
    assert ids == [UUID(saved_coupon['id'])]


def test_create_coupon_rejects_percent_above_limit(
    client, db_session, platform_admin, coupon_payload
):
    response = client.post(
        COUPONS, headers=platform_admin[0], json={**coupon_payload, 'discount_value': 96}
    )
    _assert_error(response, 422, 'VALIDATION_ERROR', 'Request validation failed')
    assert any(
        'Percent discounts must be from 1 to 95 percent.' in item['msg']
        for item in response.json()['details']
    )
    assert db_session.scalar(
        select(Coupon.id).where(Coupon.code == coupon_payload['code'].upper())
    ) is None


def test_update_coupon_rejects_unknown_id(client, db_session, platform_admin):
    coupon_id = uuid4()
    response = client.patch(
        f'{COUPONS}/{coupon_id}', headers=platform_admin[0], json={'active': False}
    )
    _assert_error(response, 404, 'NOT_FOUND', 'Discount code not found.')
    assert _update_audits(db_session, coupon_id) == []


@pytest.mark.parametrize('field,value', [('starts_at', END), ('ends_at', START)])
def test_update_coupon_rejects_equal_dates_after_merging_with_saved_schedule(
    client, db_session, platform_admin, saved_coupon, field, value
):
    coupon_id = UUID(saved_coupon['id'])
    response = client.patch(
        f'{COUPONS}/{coupon_id}', headers=platform_admin[0], json={field: value.isoformat()}
    )
    _assert_error(response, 422, 'VALIDATION_ERROR', 'The end date must be after the start date.')
    # Read persisted columns without flushing the rejected patch from the shared session.
    with db_session.no_autoflush:
        schedule = db_session.execute(
            select(Coupon.starts_at, Coupon.ends_at).where(Coupon.id == coupon_id)
        ).one()
        assert tuple(schedule) == (START, END)
        assert _update_audits(db_session, coupon_id) == []


@pytest.mark.parametrize(
    'patch, expected_active, expected_end, expected_max',
    [
        pytest.param({'name': 'Renamed discount', 'active': False}, False, END, 12, id='retain-end'),
        pytest.param({'ends_at': None, 'max_redemptions': None}, True, None, None, id='clear-end'),
    ],
)
def test_update_coupon_persists_partial_patch_and_audit(
    client, db_session, platform_admin, saved_coupon, patch, expected_active, expected_end, expected_max
):
    headers, organization_id, user_id = platform_admin
    coupon_id = UUID(saved_coupon['id'])
    response = client.patch(f'{COUPONS}/{coupon_id}', headers=headers, json=patch)
    assert response.status_code == 200, response.text
    body = response.json()
    expected_name = patch.get('name', saved_coupon['name'])
    assert body['name'] == expected_name
    assert body['active'] is expected_active
    assert body['max_redemptions'] == expected_max
    assert datetime.fromisoformat(body['starts_at'].replace('Z', '+00:00')) == START
    if expected_end is None:
        assert body['ends_at'] is None
    else:
        assert datetime.fromisoformat(body['ends_at'].replace('Z', '+00:00')) == expected_end
    for field in ('id', 'code', 'discount_type', 'discount_value', 'per_user_limit', 'currency'):
        assert body[field] == saved_coupon[field]

    db_session.expire_all()
    row = db_session.get(Coupon, coupon_id)
    assert (row.name, row.active, row.starts_at, row.ends_at) == (
        expected_name, expected_active, START, expected_end
    )
    assert (row.max_redemptions, row.per_user_limit) == (expected_max, 2)
    audit, = _update_audits(db_session, coupon_id)
    assert (audit.organization_id, audit.user_id, audit.resource_type) == (
        organization_id, user_id, 'coupon'
    )
    assert audit.new_value == {
        'active': expected_active,
        'starts_at': row.starts_at.isoformat(),
        'ends_at': row.ends_at.isoformat() if row.ends_at is not None else None,
    }
