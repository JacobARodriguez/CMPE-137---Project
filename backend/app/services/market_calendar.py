"""US equity session boundaries, computed arithmetically.

Deliberately no `zoneinfo`: it needs the `tzdata` package on Windows, which is
the team's primary development platform, and this is the only timezone work the
backend does.

There is no holiday table here on purpose. These helpers only ever *label* bars
we actually received from a provider, so a closed market shows up as an absence
of bars rather than a date we have to know about in advance.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# Regular trading hours in US Eastern wall-clock time.
_RTH_OPEN_HOUR = 9
_RTH_OPEN_MINUTE = 30
_RTH_CLOSE_HOUR = 16


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> int:
    """Day-of-month of the nth `weekday` (Mon=0) in a month."""
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    offset = (weekday - first.weekday()) % 7
    return 1 + offset + (n - 1) * 7


def et_utc_offset_hours(instant_utc: datetime) -> int:
    """Hours to subtract from UTC for US Eastern: 4 under EDT, 5 under EST.

    Implements the post-2007 rule: DST runs from 02:00 local on the second
    Sunday of March to 02:00 local on the first Sunday of November.
    """
    year = instant_utc.year
    # 02:00 EST == 07:00 UTC; 02:00 EDT == 06:00 UTC.
    start = datetime(year, 3, _nth_weekday(year, 3, 6, 2), 7, tzinfo=timezone.utc)
    end = datetime(year, 11, _nth_weekday(year, 11, 6, 1), 6, tzinfo=timezone.utc)
    return 4 if start <= instant_utc < end else 5


def _et_date_parts(instant_utc: datetime) -> tuple[int, int, int, int]:
    """The Eastern calendar date for a UTC instant, plus that date's offset."""
    offset = et_utc_offset_hours(instant_utc)
    local = instant_utc - timedelta(hours=offset)
    return local.year, local.month, local.day, offset


def session_open_utc(instant_utc: datetime) -> datetime:
    """09:30 ET on the Eastern date containing `instant_utc`, as UTC."""
    year, month, day, offset = _et_date_parts(instant_utc)
    return datetime(
        year, month, day, _RTH_OPEN_HOUR + offset, _RTH_OPEN_MINUTE, tzinfo=timezone.utc
    )


def rth_close_utc(instant_utc: datetime) -> datetime:
    """16:00 ET on the Eastern date containing `instant_utc`, as UTC."""
    year, month, day, offset = _et_date_parts(instant_utc)
    return datetime(year, month, day, _RTH_CLOSE_HOUR + offset, tzinfo=timezone.utc)
