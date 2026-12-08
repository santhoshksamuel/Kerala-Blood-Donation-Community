"""Date and time helpers (design 4.3, 6.3; Req 13.1-13.3, BR-004).

Business dates (donation date, suppression end, audit day) use the
Asia/Kolkata calendar. Timestamps are stored in UTC.

``add_calendar_months`` implements calendar-month arithmetic with month-end
clamping (A-08), for example:

    2026-11-30 + 3 months -> 2027-02-28
    2027-11-30 + 3 months -> 2028-02-29   (leap year)
    2026-03-31 + 3 months -> 2026-06-30
    2026-01-15 + 3 months -> 2026-04-15

It never adds a fixed number of days.

Time zone: ``zoneinfo`` is used when the IANA database is available (it is on
Lambda's Amazon Linux). Otherwise a fixed UTC+05:30 offset is used, which is
exact because India has no daylight saving time.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Optional

try:
    from zoneinfo import ZoneInfo

    IST: tzinfo = ZoneInfo("Asia/Kolkata")
except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError or missing tzdata
    IST = timezone(timedelta(hours=5, minutes=30), "IST")


def now_utc() -> datetime:
    """Current time as an aware UTC datetime."""
    return datetime.now(timezone.utc)


def utc_timestamp(moment: Optional[datetime] = None) -> str:
    """ISO-8601 UTC timestamp with millisecond precision, e.g. ``2026-11-30T04:15:00.000Z``."""
    value = (moment or now_utc()).astimezone(timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def epoch_seconds(moment: Optional[datetime] = None) -> int:
    """Unix time in whole seconds (used for DynamoDB TTL and token expiry)."""
    return int((moment or now_utc()).timestamp())


def to_ist(moment: datetime) -> datetime:
    """Convert an aware datetime to Asia/Kolkata. Naive datetimes are rejected."""
    if moment.tzinfo is None:
        raise ValueError("Naive datetime: time zone is required.")
    return moment.astimezone(IST)


def ist_date(moment: datetime) -> date:
    """Calendar date in Asia/Kolkata for an aware datetime."""
    return to_ist(moment).date()


def today_ist(now: Optional[datetime] = None) -> date:
    """Today's date in Asia/Kolkata. ``now`` (aware) can be injected for tests."""
    return ist_date(now or now_utc())


def parse_iso_date(value: str) -> date:
    """Parse a strict ``YYYY-MM-DD`` string. Raises ``ValueError`` otherwise."""
    if not isinstance(value, str) or len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise ValueError("Expected a date in YYYY-MM-DD format.")
    return date.fromisoformat(value)


def format_iso_date(value: date) -> str:
    return value.isoformat()


def add_calendar_months(start: date, months: int) -> date:
    """Add ``months`` calendar months to ``start``, clamping to the month end.

    The day of month is kept when the target month has it; otherwise the last
    day of the target month is used. ``months`` may be negative.
    """
    if isinstance(start, datetime):
        raise TypeError("add_calendar_months expects a date, not a datetime.")
    if isinstance(months, bool) or not isinstance(months, int):
        raise TypeError("months must be an integer.")
    month_index = start.year * 12 + (start.month - 1) + months
    year, month0 = divmod(month_index, 12)
    month = month0 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(start.day, last_day))
