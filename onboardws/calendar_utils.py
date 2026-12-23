"""Date helpers. Ages and SLAs are counted in business days (Monday to Friday, no holidays)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


def business_days_between(start: date, end: date) -> int:
    """Number of weekdays in the half-open interval (start, end].

    Returns 0 when end is not after start, so a future-dated event never has a negative age.
    A task last updated on Friday and reviewed the next Monday is 1 business day old.
    """
    if end <= start:
        return 0
    total = (end - start).days
    weeks, extra = divmod(total, 7)
    count = weeks * 5
    day = start + timedelta(days=weeks * 7)
    for _ in range(extra):
        day += timedelta(days=1)
        if day.weekday() < 5:
            count += 1
    return count


def add_business_days(start: date, n: int) -> date:
    """The date n business days after start (n >= 0). Starting on a weekend counts from that weekend."""
    if n < 0:
        raise ValueError("n must be non-negative")
    day = start
    left = n
    while left > 0:
        day += timedelta(days=1)
        if day.weekday() < 5:
            left -= 1
    return day


def local_date(instant: datetime, tz: str) -> date:
    """The calendar date of a timezone-aware instant in the named IANA timezone.

    A review run at 23:30 UTC on Monday is already Tuesday in Kolkata, so the same instant gives
    different ages for accounts in different timezones.
    """
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("instant must be timezone-aware")
    return instant.astimezone(ZoneInfo(tz)).date()
