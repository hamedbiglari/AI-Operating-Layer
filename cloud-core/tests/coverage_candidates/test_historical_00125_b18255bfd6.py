import pytest
from sqlalchemy.exc import IntegrityError

from app.services.commerce_service import _offer_constraint_message


@pytest.mark.parametrize(
    ("constraint", "expected"),
    [
        (
            "ck_offers_validity_window_ordered",
            "valid_until must be later than valid_from.",
        ),
        ("ck_offers_price_non_negative", "price cannot be negative."),
        (
            "ck_offers_stock_quantity_non_negative",
            "stock_quantity cannot be negative.",
        ),
        ("some_other_constraint", "Offer violates a database constraint."),
    ],
)
def test_offer_constraint_message_uses_database_error_detail(
    constraint: str, expected: str
) -> None:
    error = IntegrityError("INSERT", {}, Exception(f"violates {constraint}"))

    assert _offer_constraint_message(error) == expected


def test_offer_constraint_message_falls_back_when_orig_is_absent() -> None:
    error = IntegrityError("INSERT", {}, None)

    assert _offer_constraint_message(error) == "Offer violates a database constraint."
