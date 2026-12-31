from calendar import monthrange
from datetime import datetime, timedelta, timezone

import pytest

from app.services.visibility_service import period_bounds


@pytest.mark.parametrize("year", [1900, 1999, 2000, 2024, 2025])
@pytest.mark.parametrize("month", range(1, 13))
def test_period_bounds_spans_one_utc_calendar_month(year: int, month: int) -> None:
    start, end = period_bounds(f"{year:04d}-{month:02d}")

    expected_start = datetime(year, month, 1, tzinfo=timezone.utc)
    days_in_month = monthrange(year, month)[1]
    assert start == expected_start
    assert end == expected_start + timedelta(days=days_in_month)
    assert start.tzinfo is timezone.utc
    assert end.tzinfo is timezone.utc


@pytest.mark.parametrize(
    "period_key",
    ["", "2024", "2024/02", "2024-00", "2024-13", "2024-02-01", None, 202402],
)
def test_period_bounds_reports_invalid_period_keys(period_key: object) -> None:
    with pytest.raises(ValueError, match=r"^period_key must use the YYYY-MM format$"):
        period_bounds(period_key)
