from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.api.v1.promotions import _out
from app.core.config import settings
from app.models.coupon import Coupon


@pytest.mark.parametrize(
    "ends_at,active,max_redemptions,per_user_limit",
    [
        (None, True, None, 1),
        (datetime(2030, 1, 1, tzinfo=timezone.utc), False, 25, 3),
    ],
)
def test_out_serializes_coupon_fields_and_configured_currency(
    ends_at, active, max_redemptions, per_user_limit
):
    starts_at = datetime(2029, 1, 1, tzinfo=timezone.utc)
    created_at = datetime(2028, 12, 1, tzinfo=timezone.utc)
    updated_at = datetime(2028, 12, 2, tzinfo=timezone.utc)
    coupon = Coupon(
        id=uuid4(),
        code="WINTER_25",
        name="Winter offer",
        discount_type="percent",
        discount_value=25,
        min_amount_cents=500,
        starts_at=starts_at,
        ends_at=ends_at,
        active=active,
        max_redemptions=max_redemptions,
        per_user_limit=per_user_limit,
        created_at=created_at,
        updated_at=updated_at,
    )

    result = _out(coupon)

    assert result == {
        "id": coupon.id,
        "code": "WINTER_25",
        "name": "Winter offer",
        "discount_type": "percent",
        "discount_value": 25,
        "min_amount_cents": 500,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "active": active,
        "max_redemptions": max_redemptions,
        "per_user_limit": per_user_limit,
        "created_at": created_at,
        "updated_at": updated_at,
        "currency": settings.WALLET_CURRENCY,
    }
    assert result["currency"] == settings.WALLET_CURRENCY
    assert "organization_id" not in result
    assert "created_by_user_id" not in result
