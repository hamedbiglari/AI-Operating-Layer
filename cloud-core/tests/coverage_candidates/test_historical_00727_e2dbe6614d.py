from datetime import datetime, timezone

from app.services import chat_research_service


def test_now_returns_the_current_instant_in_utc(monkeypatch):
    frozen_instant = datetime(2026, 12, 19, 14, 35, 27, 482019, tzinfo=timezone.utc)
    requested_timezones = []

    class FrozenDateTime:
        @staticmethod
        def now(tz=None):
            requested_timezones.append(tz)
            if tz is None:
                return frozen_instant.replace(tzinfo=None)
            return frozen_instant.astimezone(tz)

    monkeypatch.setattr(chat_research_service, "datetime", FrozenDateTime)

    result = chat_research_service._now()

    assert result == frozen_instant
    assert result.tzinfo is timezone.utc
    assert requested_timezones == [timezone.utc]
