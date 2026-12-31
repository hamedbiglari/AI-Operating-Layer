from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.api.v1.promotions import CouponCreate


@pytest.fixture
def coupon_data():
    start = datetime(2030, 1, 1, tzinfo=timezone.utc)
    return {
        "code": "  spring_2030 ",
        "name": "Spring sale",
        "discount_type": "percent",
        "discount_value": 20,
        "min_amount_cents": 0,
        "starts_at": start,
        "ends_at": start + timedelta(days=7),
    }


def test_coupon_strips_and_uppercases_code(coupon_data):
    coupon = CouponCreate(**coupon_data)

    assert coupon.code == "SPRING_2030"
    assert coupon.starts_at == coupon_data["starts_at"]
    assert coupon.ends_at > coupon.starts_at


@pytest.mark.parametrize("code", ["a b", "a!bc", "-abc", "_abc", "éabc"])
def test_coupon_rejects_codes_outside_allowed_alphabet(coupon_data, code):
    coupon_data["code"] = code

    with pytest.raises(ValidationError, match="Use 3–40 uppercase letters"):
        CouponCreate(**coupon_data)


@pytest.mark.parametrize("code", ["ab", "x" * 41, ""])
def test_coupon_field_length_validation_precedes_model_validator(coupon_data, code):
    coupon_data["code"] = code

    with pytest.raises(ValidationError) as error:
        CouponCreate(**coupon_data)

    message = str(error.value)
    if len(code) < 3:
        assert "at least 3 characters" in message
    else:
        assert "at most 40 characters" in message


@pytest.mark.parametrize("value", [1, 95])
def test_percent_discount_accepts_inclusive_boundaries(coupon_data, value):
    coupon_data["discount_value"] = value

    coupon = CouponCreate(**coupon_data)

    assert coupon.discount_value == value


@pytest.mark.parametrize("value", [96, 100])
def test_percent_discount_rejects_values_above_maximum(coupon_data, value):
    coupon_data["discount_value"] = value

    with pytest.raises(ValidationError, match="Percent discounts must be from 1 to 95 percent"):
        CouponCreate(**coupon_data)


def test_zero_percent_is_rejected_by_field_constraint(coupon_data):
    coupon_data["discount_value"] = 0

    with pytest.raises(ValidationError) as error:
        CouponCreate(**coupon_data)

    assert "greater than 0" in str(error.value)


def test_fixed_discount_is_not_subject_to_percent_ceiling(coupon_data):
    coupon_data.update(discount_type="fixed", discount_value=10000)

    coupon = CouponCreate(**coupon_data)

    assert coupon.discount_type == "fixed"
    assert coupon.discount_value == 10000


def test_start_date_requires_timezone(coupon_data):
    coupon_data["starts_at"] = datetime(2030, 1, 1)

    with pytest.raises(ValidationError, match="Schedule dates must include a timezone"):
        CouponCreate(**coupon_data)


def test_end_date_requires_timezone_when_present(coupon_data):
    coupon_data["ends_at"] = datetime(2030, 1, 8)

    with pytest.raises(ValidationError, match="Schedule dates must include a timezone"):
        CouponCreate(**coupon_data)


def test_end_date_must_follow_start_date(coupon_data):
    coupon_data["ends_at"] = coupon_data["starts_at"]

    with pytest.raises(ValidationError, match="The end date must be after the start date"):
        CouponCreate(**coupon_data)


def test_end_date_is_optional(coupon_data):
    coupon_data["ends_at"] = None

    coupon = CouponCreate(**coupon_data)

    assert coupon.ends_at is None
