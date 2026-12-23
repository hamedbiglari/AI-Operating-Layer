from datetime import datetime, timedelta, timezone, tzinfo

import pytest

from app.services.knowledge_refresh_schedule_service import next_occurrence


class NoOffset(tzinfo):
    def utcoffset(self, dt):
        return None


@pytest.mark.parametrize("clock", [
    datetime(2024, 1, 1),
    datetime(2024, 1, 1, tzinfo=NoOffset()),
])
def test_schedule_rejects_naive_clock(clock):
    with pytest.raises(ValueError, match="timezone-aware"):
        next_occurrence(frequency="daily", timezone_name="UTC", local_time="03:00", now=clock)


def test_schedule_accepts_aware_clock():
    clock = datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=2)))
    assert next_occurrence(frequency="daily", timezone_name="UTC", local_time="03:00", now=clock) == datetime(2024, 1, 1, 3, tzinfo=timezone.utc)
