from datetime import datetime, timezone

from app.services import publication_service


def test_now_returns_clock_instant_with_utc_timezone(monkeypatch):
    frozen_instant = datetime(2026, 12, 19, 23, 59, 58, 654321, tzinfo=timezone.utc)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return frozen_instant.replace(tzinfo=None)
            return frozen_instant.astimezone(tz)

    monkeypatch.setattr(publication_service, "datetime", FrozenDateTime)

    result = publication_service._now()

    assert isinstance(result, datetime)
    assert result.tzinfo is timezone.utc
    assert result == frozen_instant
