from datetime import datetime, timedelta, timezone, tzinfo

import pytest

from app.services import knowledge_refresh_schedule_service as schedule_service
from app.services.knowledge_refresh_schedule_service import next_occurrence

UTC = timezone.utc


def test_dst_gap_resolves_to_first_valid_local_minute():
    # New York skips 02:00–02:59 on 2026-03-08. A schedule for 02:30
    # should advance minute by minute to 03:00, then return that instant in UTC.
    result = next_occurrence(
        frequency="weekly",
        timezone_name="America/New_York",
        local_time="02:30",
        weekday=6,
        now=datetime(2026, 3, 7, 12, tzinfo=UTC),
    )

    assert result == datetime(2026, 3, 8, 7, tzinfo=UTC)


class _NonRoundTrippingTimezone(tzinfo):
    """Simulate a timezone that rejects every candidate via its UTC round trip."""

    def utcoffset(self, value):
        return timedelta(0)

    def dst(self, value):
        return timedelta(0)

    def fromutc(self, value):
        return value + timedelta(minutes=1)


def test_schedule_raises_when_no_local_minute_round_trips(monkeypatch):
    zone = _NonRoundTrippingTimezone()
    monkeypatch.setattr(schedule_service, "ZoneInfo", lambda name: zone)

    with pytest.raises(
        ValueError,
        match=r"^No valid local schedule time within 48 hours of the requested time\.$",
    ):
        next_occurrence(
            frequency="daily",
            timezone_name="UTC",
            local_time="09:00",
            now=datetime(2026, 1, 1, 8, tzinfo=UTC),
        )
