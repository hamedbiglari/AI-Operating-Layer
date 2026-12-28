import pytest
from pydantic import ValidationError

from app.api.v1.promotions import CouponPatch


def test_patch_with_no_fields_is_rejected():
    with pytest.raises(ValidationError, match="At least one field is required"):
        CouponPatch()


@pytest.mark.parametrize("field", ["starts_at", "ends_at"])
def test_patch_rejects_naive_schedule_datetime(field):
    with pytest.raises(ValidationError, match="Schedule dates must include a timezone"):
        CouponPatch(**{field: "2030-01-01T12:00:00"})


def test_patch_rejects_end_not_after_start():
    with pytest.raises(ValidationError, match="The end date must be after the start date"):
        CouponPatch(
            starts_at="2030-01-02T12:00:00Z",
            ends_at="2030-01-02T12:00:00Z",
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "Winter sale"},
        {"active": False},
        {"starts_at": "2030-01-01T12:00:00Z"},
        {"ends_at": "2030-01-02T12:00:00+00:00"},
        {"starts_at": "2030-01-01T12:00:00Z", "ends_at": "2030-01-02T12:00:00Z"},
    ],
)
def test_patch_accepts_nonempty_valid_patch(payload):
    patch = CouponPatch(**payload)
    assert patch.model_fields_set == set(payload)


def test_patch_accepts_equal_instants_with_different_offsets_as_invalid_order():
    with pytest.raises(ValidationError, match="The end date must be after the start date"):
        CouponPatch(
            starts_at="2030-01-02T12:00:00+02:00",
            ends_at="2030-01-02T10:00:00Z",
        )
