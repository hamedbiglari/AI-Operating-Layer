from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from app.models.coupon import Coupon
from app.services.coupon_service import campaign_coupon_available


def _add_coupon(
    db,
    *,
    code,
    organization_id=None,
    active=True,
    starts_at=None,
    ends_at=None,
):
    coupon = Coupon(
        code=code,
        name=f"{code} coupon",
        organization_id=organization_id,
        discount_type="percent",
        discount_value=10,
        active=active,
        starts_at=starts_at or datetime.now(timezone.utc) - timedelta(days=1),
        ends_at=ends_at,
    )
    db.add(coupon)
    db.flush()
    return coupon


@pytest.mark.parametrize("code", [None, ""])
def test_campaign_coupon_available_rejects_missing_code(db_session, code):
    assert campaign_coupon_available(db_session, code) is False


def test_campaign_coupon_available_rejects_blank_code(db_session):
    assert campaign_coupon_available(db_session, "   ") is False


def test_campaign_coupon_available_accepts_active_platform_coupon(db_session):
    _add_coupon(db_session, code="PLATFORM10")

    assert campaign_coupon_available(db_session, "platform10") is True


def test_campaign_coupon_available_rejects_unknown_coupon(db_session):
    assert campaign_coupon_available(db_session, "DOES-NOT-EXIST") is False


def test_campaign_coupon_available_rejects_inactive_coupon(db_session):
    _add_coupon(db_session, code="INACTIVE10", active=False)

    assert campaign_coupon_available(db_session, "INACTIVE10") is False


def test_campaign_coupon_available_rejects_expired_coupon(db_session):
    now = datetime.now(timezone.utc)
    _add_coupon(
        db_session,
        code="EXPIRED10",
        starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(seconds=1),
    )

    assert campaign_coupon_available(db_session, "EXPIRED10") is False


def test_campaign_coupon_available_rejects_future_coupon(db_session):
    _add_coupon(
        db_session,
        code="FUTURE10",
        starts_at=datetime.now(timezone.utc) + timedelta(days=1),
    )

    assert campaign_coupon_available(db_session, "FUTURE10") is False


def test_campaign_coupon_available_rejects_tenant_scoped_coupon_without_tenant_context(
    db_session, register_org
):
    owner = register_org()
    organization_id = UUID(owner["organization"]["id"])
    _add_coupon(db_session, code="TENANT10", organization_id=organization_id)

    assert campaign_coupon_available(db_session, "TENANT10") is False
