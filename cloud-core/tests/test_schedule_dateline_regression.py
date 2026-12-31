from datetime import datetime, timezone

from app.services.knowledge_refresh_schedule_service import next_occurrence


def test_skipped_local_date_advances_to_first_valid_minute():
    result = next_occurrence(
        frequency="daily", timezone_name="Pacific/Apia", local_time="03:00",
        now=datetime(2011, 12, 29, 14, tzinfo=timezone.utc),
    )
    assert result == datetime(2011, 12, 30, 10, tzinfo=timezone.utc)


def test_dst_gap_still_advances_to_first_valid_minute():
    result = next_occurrence(
        frequency="weekly", timezone_name="America/New_York", local_time="02:30",
        weekday=6, now=datetime(2024, 3, 10, 5, tzinfo=timezone.utc),
    )
    assert result == datetime(2024, 3, 10, 7, tzinfo=timezone.utc)


def test_dst_fold_uses_first_occurrence():
    result = next_occurrence(
        frequency="weekly", timezone_name="America/New_York", local_time="01:30",
        weekday=6, now=datetime(2024, 11, 3, 4, tzinfo=timezone.utc),
    )
    assert result == datetime(2024, 11, 3, 5, 30, tzinfo=timezone.utc)
