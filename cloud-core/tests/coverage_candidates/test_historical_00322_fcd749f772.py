"""Regression tests for numeric fields in Search Console CSV exports."""

import pytest

from app.services.demand_service import _num


@pytest.mark.parametrize("value", [None, "", " \t "])
def test_num_returns_none_for_missing_fields(value: str | None) -> None:
    assert _num(value) is None


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        pytest.param("N/A", float, id="malformed-decimal"),
        pytest.param("NaN", int, id="integer-conversion-rejects-nan"),
    ],
)
def test_num_returns_none_for_unusable_fields(
    value: str, kind: type[float] | type[int]
) -> None:
    assert _num(value, kind) is None


def test_num_parses_grouped_integer_count() -> None:
    result = _num(" 1,234 ", int)
    assert type(result) is int
    assert result == 1234


def test_num_parses_percent_as_a_numeric_magnitude() -> None:
    result = _num(" 3.53% ")
    assert type(result) is float
    assert result == pytest.approx(3.53)
