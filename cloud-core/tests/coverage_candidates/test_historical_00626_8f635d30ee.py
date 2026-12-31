from datetime import datetime, timedelta, timezone, tzinfo

import pytest

from app.services.knowledge_refresh_schedule_service import next_occurrence


UTC = timezone.utc


class NoOffsetTimezone(tzinfo):
    def utcoffset(self, dt):
        return None


def test_manual_frequency_returns_no_occurrence_without_parsing_other_inputs():
    assert next_occurrence(
        frequency='manual',
        timezone_name='not/a-timezone',
        local_time='not-a-time',
        now=datetime(2026, 12, 16, tzinfo=UTC),
    ) is None


@pytest.mark.parametrize('frequency', ['unknown', 'hourly', ''])
def test_unknown_frequency_is_rejected(frequency):
    with pytest.raises(ValueError, match='Unknown schedule frequency'):
        next_occurrence(
            frequency=frequency, timezone_name='UTC', local_time='03:00',
            now=datetime(2026, 12, 16, tzinfo=UTC),
        )


@pytest.mark.parametrize(
    'timezone_name,local_time',
    [
        ('Invalid/Zone', '03:00'),
        ('UTC', '25:00'),
        ('UTC', None),
        ('UTC', '03:00+02:00'),
        ('UTC', '03:00Z'),
        ('UTC', '03:00:30'),
        ('UTC', '0300'),
    ],
)
def test_invalid_timezone_or_local_time_is_rejected(timezone_name, local_time):
    with pytest.raises(ValueError, match='valid IANA timezone and local time'):
        next_occurrence(
            frequency='daily', timezone_name=timezone_name, local_time=local_time,
            now=datetime(2026, 12, 16, tzinfo=UTC),
        )


@pytest.mark.parametrize('clock_timezone', [None, NoOffsetTimezone()])
def test_clock_without_utc_offset_is_rejected(clock_timezone):
    with pytest.raises(ValueError, match='timezone-aware'):
        next_occurrence(
            frequency='daily', timezone_name='UTC', local_time='03:00',
            now=datetime(2026, 12, 16, 2, tzinfo=clock_timezone),
        )


@pytest.mark.parametrize('weekday', [None, -1, 7])
def test_weekly_requires_weekday_in_range(weekday):
    with pytest.raises(ValueError, match='weekday from 0 through 6'):
        next_occurrence(
            frequency='weekly', timezone_name='UTC', local_time='03:00',
            now=datetime(2026, 12, 16, 2, tzinfo=UTC), weekday=weekday,
        )


@pytest.mark.parametrize(
    'weekday,hour,expected',
    [
        (2, 2, datetime(2026, 12, 16, 3, tzinfo=UTC)),
        (2, 3, datetime(2026, 12, 23, 3, tzinfo=UTC)),
        (0, 2, datetime(2026, 12, 21, 3, tzinfo=UTC)),
    ],
)
def test_weekly_selects_first_future_occurrence_on_requested_weekday(weekday, hour, expected):
    assert next_occurrence(
        frequency='weekly', timezone_name='UTC', local_time='03:00',
        now=datetime(2026, 12, 16, hour, tzinfo=UTC), weekday=weekday,
    ) == expected


@pytest.mark.parametrize('frequency', ['monthly', 'quarterly', 'semiannual', 'annual'])
@pytest.mark.parametrize('day_of_month', [None, 0, 29])
def test_month_based_frequencies_require_day_between_one_and_28(frequency, day_of_month):
    with pytest.raises(ValueError, match='day from 1 through 28'):
        next_occurrence(
            frequency=frequency, timezone_name='UTC', local_time='03:00',
            now=datetime(2026, 12, 16, 2, tzinfo=UTC),
            day_of_month=day_of_month, month_of_year=1,
        )


@pytest.mark.parametrize('month_of_year', [None, 0, 13])
def test_annual_frequency_requires_valid_month(month_of_year):
    with pytest.raises(ValueError, match='month from 1 through 12'):
        next_occurrence(
            frequency='annual', timezone_name='UTC', local_time='03:00',
            now=datetime(2026, 12, 16, 2, tzinfo=UTC),
            day_of_month=1, month_of_year=month_of_year,
        )


@pytest.mark.parametrize('interval_days', [None, 0, 3651])
def test_custom_frequency_requires_interval_between_one_and_3650(interval_days):
    with pytest.raises(ValueError, match='interval from 1 through 3650'):
        next_occurrence(
            frequency='custom', timezone_name='UTC', local_time='03:00',
            now=datetime(2026, 12, 16, 2, tzinfo=UTC), interval_days=interval_days,
        )


@pytest.mark.parametrize(
    'interval_days,expected',
    [
        (7, datetime(2026, 12, 30, 3, tzinfo=UTC)),
        (3650, datetime(2036, 12, 20, 3, tzinfo=UTC)),
    ],
)
def test_custom_schedule_starts_one_full_local_date_interval_ahead(interval_days, expected):
    assert next_occurrence(
        frequency='custom', timezone_name='UTC', local_time='03:00',
        now=datetime(2026, 12, 23, 3, tzinfo=UTC), interval_days=interval_days,
    ) == expected


@pytest.mark.parametrize(
    'frequency,kwargs', [('daily', {}), ('custom', {'interval_days': 1})],
)
def test_midnight_rollback_skips_a_nominal_future_date_whose_first_occurrence_passed(
    frequency, kwargs,
):
    # Goose Bay rolled back to October 31 after November 1 at 00:00 had occurred.
    assert next_occurrence(
        frequency=frequency, timezone_name='America/Goose_Bay', local_time='00:00',
        now=datetime(2009, 11, 1, 3, 30, tzinfo=UTC), **kwargs,
    ) == datetime(2009, 11, 2, 4, tzinfo=UTC)


def test_custom_interval_uses_local_dates_across_dst_transition():
    assert next_occurrence(
        frequency='custom', timezone_name='America/New_York', local_time='03:00',
        now=datetime(2026, 3, 8, 2, tzinfo=UTC), interval_days=1,
    ) == datetime(2026, 3, 8, 7, tzinfo=UTC)


def test_monthly_frequency_advances_to_following_month_after_occurrence():
    assert next_occurrence(
        frequency='monthly', timezone_name='UTC', local_time='03:00',
        now=datetime(2026, 12, 28, 3, tzinfo=UTC), day_of_month=28,
    ) == datetime(2027, 1, 28, 3, tzinfo=UTC)


@pytest.mark.parametrize(
    'frequency,month,day_of_month',
    [('monthly', 2, 28), ('quarterly', 4, 1), ('semiannual', 7, 28)],
)
def test_month_based_schedule_keeps_future_occurrence_in_current_period(
    frequency, month, day_of_month,
):
    assert next_occurrence(
        frequency=frequency, timezone_name='UTC', local_time='03:00',
        now=datetime(2026, month, day_of_month, 2, 59, 59, tzinfo=UTC),
        day_of_month=day_of_month,
    ) == datetime(2026, month, day_of_month, 3, tzinfo=UTC)


@pytest.mark.parametrize(
    'now,expected',
    [
        (datetime(2026, 5, 10, 2, tzinfo=UTC), datetime(2026, 5, 10, 3, tzinfo=UTC)),
        (datetime(2026, 5, 10, 3, tzinfo=UTC), datetime(2027, 5, 10, 3, tzinfo=UTC)),
    ],
)
def test_annual_frequency_uses_selected_month_and_future_year_if_needed(now, expected):
    assert next_occurrence(
        frequency='annual', timezone_name='UTC', local_time='03:00', now=now,
        day_of_month=10, month_of_year=5,
    ) == expected


def test_dst_gap_is_resolved_to_first_valid_local_minute():
    assert next_occurrence(
        frequency='weekly', timezone_name='America/New_York', local_time='02:30',
        now=datetime(2026, 3, 7, 12, tzinfo=UTC), weekday=6,
    ) == datetime(2026, 3, 8, 7, tzinfo=UTC)


def test_dst_fold_uses_first_occurrence():
    assert next_occurrence(
        frequency='weekly', timezone_name='America/New_York', local_time='01:30',
        now=datetime(2026, 10, 31, 12, tzinfo=UTC), weekday=6,
    ) == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)


def test_weekly_schedule_moves_to_next_week_after_first_occurrence_in_a_fold():
    assert next_occurrence(
        frequency='weekly', timezone_name='America/New_York', local_time='01:30',
        now=datetime(2026, 11, 1, 6, tzinfo=UTC), weekday=6,
    ) == datetime(2026, 11, 8, 6, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    'frequency,kwargs,expected',
    [
        ('daily', {}, datetime(2026, 12, 16, 3, tzinfo=UTC)),
        ('quarterly', {'day_of_month': 16}, datetime(2027, 1, 16, 3, tzinfo=UTC)),
        ('semiannual', {'day_of_month': 16}, datetime(2027, 1, 16, 3, tzinfo=UTC)),
    ],
)
def test_calendar_frequencies_return_expected_future_occurrence(frequency, kwargs, expected):
    assert next_occurrence(
        frequency=frequency, timezone_name='UTC', local_time='03:00',
        now=datetime(2026, 12, 16, 2, tzinfo=UTC), **kwargs,
    ) == expected


@pytest.mark.parametrize(
    'frequency,month,next_month', [('quarterly', 4, 7), ('semiannual', 1, 7)],
)
def test_schedule_advances_from_exact_occurrence_to_next_calendar_period(
    frequency, month, next_month,
):
    assert next_occurrence(
        frequency=frequency, timezone_name='UTC', local_time='03:00',
        now=datetime(2026, month, 16, 3, tzinfo=UTC), day_of_month=16,
    ) == datetime(2026, next_month, 16, 3, tzinfo=UTC)


def test_quarterly_schedule_advances_from_expired_quarter_to_next_calendar_quarter():
    assert next_occurrence(
        frequency='quarterly', timezone_name='UTC', local_time='03:00',
        now=datetime(2026, 12, 16, 3, tzinfo=UTC), day_of_month=16,
    ) == datetime(2027, 1, 16, 3, tzinfo=UTC)


@pytest.mark.parametrize('hour', [3, 4])
def test_daily_schedule_with_local_time_reached_uses_next_day(hour):
    assert next_occurrence(
        frequency='daily', timezone_name='UTC', local_time='03:00',
        now=datetime(2026, 12, 16, hour, tzinfo=UTC),
    ) == datetime(2026, 12, 17, 3, tzinfo=UTC)


def test_daily_schedule_uses_the_schedule_zones_date_and_returns_utc():
    result = next_occurrence(
        frequency='daily', timezone_name='America/New_York', local_time='20:00',
        now=datetime(2026, 12, 16, 3, tzinfo=timezone(timedelta(hours=2))),
    )
    assert result == datetime(2026, 12, 17, 1, tzinfo=UTC)
    assert result.tzinfo is UTC


def test_weekly_schedule_advances_a_skipped_local_date_to_the_first_valid_minute():
    # Apia skipped Friday, December 30, 2011 when it changed UTC offset.
    assert next_occurrence(
        frequency='weekly', timezone_name='Pacific/Apia', local_time='03:00',
        now=datetime(2011, 12, 29, 14, tzinfo=UTC), weekday=4,
    ) == datetime(2011, 12, 30, 10, tzinfo=UTC)


def test_daily_schedule_can_return_an_occurrence_on_the_last_representable_date():
    assert next_occurrence(
        frequency='daily', timezone_name='UTC', local_time='03:00',
        now=datetime(9999, 12, 31, 2, 59, 59, tzinfo=UTC),
    ) == datetime(9999, 12, 31, 3, tzinfo=UTC)


def test_daily_schedule_currently_overflows_after_the_last_representable_occurrence():
    # Characterize the current exception so a future normalization to ValueError is visible.
    with pytest.raises(OverflowError, match='date value out of range'):
        next_occurrence(
            frequency='daily', timezone_name='UTC', local_time='03:00',
            now=datetime(9999, 12, 31, 3, tzinfo=UTC),
        )
