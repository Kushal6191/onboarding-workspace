from datetime import date, datetime, timezone

import pytest

from onboardws.calendar_utils import add_business_days, business_days_between, local_date


def test_same_day_and_reversed_are_zero():
    d = date(2026, 11, 2)
    assert business_days_between(d, d) == 0
    assert business_days_between(date(2026, 11, 5), d) == 0  # never negative


def test_friday_to_monday_is_one_business_day():
    assert business_days_between(date(2026, 10, 30), date(2026, 11, 2)) == 1


def test_weekend_start_and_end():
    sat, sun, mon = date(2026, 10, 31), date(2026, 11, 1), date(2026, 11, 2)
    assert business_days_between(sat, mon) == 1
    assert business_days_between(sat, sun) == 0
    assert business_days_between(date(2026, 10, 29), sun) == 1  # Thursday to Sunday counts Friday only


def test_full_weeks_and_remainder():
    start = date(2026, 10, 5)  # Monday
    assert business_days_between(start, date(2026, 10, 12)) == 5
    assert business_days_between(start, date(2026, 10, 19)) == 10
    assert business_days_between(start, date(2026, 10, 21)) == 12  # two weeks plus Tue, Wed


def test_matches_brute_force_over_many_ranges():
    from datetime import timedelta

    base = date(2026, 1, 1)
    for a in range(0, 14):
        for b in range(0, 60):
            s, e = base + timedelta(days=a), base + timedelta(days=a + b)
            brute = sum(1 for i in range(1, b + 1) if (s + timedelta(days=i)).weekday() < 5)
            assert business_days_between(s, e) == brute


def test_add_business_days_skips_weekends():
    assert add_business_days(date(2026, 10, 30), 1) == date(2026, 11, 2)
    assert add_business_days(date(2026, 11, 2), 0) == date(2026, 11, 2)
    assert add_business_days(date(2026, 11, 2), 5) == date(2026, 11, 9)
    with pytest.raises(ValueError):
        add_business_days(date(2026, 11, 2), -1)


def test_local_date_differs_by_timezone_for_the_same_instant():
    instant = datetime(2026, 11, 2, 23, 30, tzinfo=timezone.utc)
    assert local_date(instant, "America/New_York") == date(2026, 11, 2)
    assert local_date(instant, "Asia/Kolkata") == date(2026, 11, 3)
    assert local_date(instant, "Australia/Sydney") == date(2026, 11, 3)


def test_local_date_handles_dst_change_day():
    # US clocks go back on 2026-11-01 at 06:00 UTC; 05:30 UTC is still 01:30 EDT, 06:30 UTC is 01:30 EST.
    assert local_date(datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc), "America/New_York") == date(2026, 11, 1)
    assert local_date(datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc), "America/New_York") == date(2026, 11, 1)
    assert local_date(datetime(2026, 11, 1, 4, 30, tzinfo=timezone.utc), "America/New_York") == date(2026, 11, 1)
    assert local_date(datetime(2026, 11, 1, 3, 59, tzinfo=timezone.utc), "America/New_York") == date(2026, 10, 31)


def test_local_date_requires_aware_datetime():
    with pytest.raises(ValueError):
        local_date(datetime(2026, 11, 2, 12, 0), "UTC")
