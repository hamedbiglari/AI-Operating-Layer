from datetime import datetime, timezone

import pytest

from app.services.knowledge_refresh_schedule_service import next_occurrence


@pytest.mark.parametrize("local_time", ["03:00+02:00", "03:00Z", "03:00:30", "0300"])
def test_direct_schedule_rejects_non_hhmm_time(local_time):
    with pytest.raises(ValueError, match="valid IANA timezone and local time"):
        next_occurrence(
            frequency="daily", timezone_name="UTC", local_time=local_time,
            now=datetime(2024, 1, 1, tzinfo=timezone.utc),
        )


def test_direct_schedule_accepts_hhmm_time():
    assert next_occurrence(
        frequency="daily", timezone_name="UTC", local_time="03:00",
        now=datetime(2024, 1, 1, tzinfo=timezone.utc),
    ) == datetime(2024, 1, 1, 3, tzinfo=timezone.utc)
