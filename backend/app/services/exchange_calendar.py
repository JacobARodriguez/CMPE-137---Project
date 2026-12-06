"""US equity exchange calendar and market session state (America/New_York).

Two sources, one shape:

* Alpaca's trading calendar (`GET /v2/calendar`), the authoritative source:
  it carries holidays, early closes and one-off closures, plus the extended
  session window Alpaca supports (04:00-20:00 ET).
* NYSE's published holiday and early-close rules, computed here. Used when no
  Alpaca key is configured or the API is unreachable, and labelled as such:
  it cannot know about unscheduled closures (e.g. a national day of mourning).

All wall-clock work goes through the IANA zone `America/New_York` via
`zoneinfo`, so daylight saving time follows the real rules rather than a
hard-coded offset. (`tzdata` provides the zone database on Windows.)

Overnight trading is not modelled: the configured data feeds do not cover it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")

REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
EXTENDED_OPEN = time(4, 0)
EXTENDED_CLOSE = time(20, 0)
# On early-close days the after-hours session ends four hours after the close.
EARLY_EXTENDED_CLOSE = time(17, 0)


# One trading day's regular and extended-hours open and close times.
@dataclass(frozen=True, slots=True)
class TradingDay:
    day: date
    open: datetime  # aware, America/New_York
    close: datetime
    extended_open: datetime
    extended_close: datetime

    # True if the market closes before 4:00 PM (e.g. day after Thanksgiving).
    @property
    def early_close(self) -> bool:
        return self.close.time() < REGULAR_CLOSE


@dataclass(frozen=True, slots=True)
class Segment:
    """A stretch of time with one session state, in UTC."""

    start: datetime
    end: datetime
    state: str  # "regular" | "pre_market" | "after_hours" | "closed"


@dataclass(frozen=True, slots=True)
class OffsetSpan:
    """New York's UTC offset from `start` onwards (until the next span)."""

    start: datetime
    offset_seconds: int
    abbreviation: str  # "EST" | "EDT"


# Market state at a moment: open, pre-market, after-hours or closed (and
# why), plus the next open/close times.
@dataclass(frozen=True, slots=True)
class SessionState:
    now: datetime
    state: str  # "regular" | "pre_market" | "after_hours" | "closed"
    # Why the market is closed: "weekend" | "holiday" | "overnight" | None.
    closed_reason: str | None
    holiday_name: str | None
    today: TradingDay | None
    last_completed: TradingDay | None
    next_open: datetime | None
    next_close: datetime | None
    segments: list[Segment]
    offsets: list[OffsetSpan]
    trading_days: list[TradingDay]
    source: str  # "alpaca" | "rules"
    # Weekday closures in the window, named, so the client can label a holiday
    # it rolls into after its last fetch.
    closures: tuple[tuple[date, str], ...] = ()


# ------------------------------------------------------------ NYSE rules ---


# The n-th given weekday of a month, e.g. the 3rd Monday of January.
def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


# The last given weekday of a month, e.g. the last Monday of May.
def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month = (h + m - 7 * n + 114) // 31
    day = (h + m - 7 * n + 114) % 31 + 1
    return date(year, month, day)


def _observed(day: date) -> date:
    """Saturday holidays move to Friday, Sunday holidays to Monday."""
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def nyse_holidays(year: int) -> dict[date, str]:
    """Full-day NYSE closures for `year` under the exchange's standing rules."""
    holidays: dict[date, str] = {}
    new_year = date(year, 1, 1)
    # NYSE does not close on Friday Dec 31 when Jan 1 falls on a Saturday.
    if new_year.weekday() != 5:
        holidays[_observed(new_year)] = "New Year's Day"
    holidays[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    holidays[_nth_weekday(year, 2, 0, 3)] = "Washington's Birthday"
    holidays[_easter(year) - timedelta(days=2)] = "Good Friday"
    holidays[_last_weekday(year, 5, 0)] = "Memorial Day"
    if year >= 2022:
        holidays[_observed(date(year, 6, 19))] = "Juneteenth"
    holidays[_observed(date(year, 7, 4))] = "Independence Day"
    holidays[_nth_weekday(year, 9, 0, 1)] = "Labor Day"
    holidays[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"
    holidays[_observed(date(year, 12, 25))] = "Christmas Day"
    return holidays


def nyse_early_closes(year: int) -> dict[date, str]:
    """1:00 PM ET closes: July 3, the day after Thanksgiving, Christmas Eve."""
    closes: dict[date, str] = {}
    july3 = date(year, 7, 3)
    if july3.weekday() <= 3:  # Mon-Thu; a Friday July 3 is the observed holiday
        closes[july3] = "Day before Independence Day"
    closes[_nth_weekday(year, 11, 3, 4) + timedelta(days=1)] = "Day after Thanksgiving"
    eve = date(year, 12, 24)
    if eve.weekday() <= 3:
        closes[eve] = "Christmas Eve"
    return closes


# The NYSE holiday name for `day`, or None if it is not a holiday.
def holiday_name(day: date) -> str | None:
    return nyse_holidays(day.year).get(day)


# Combines a date and a clock time in New York time.
def _at(day: date, clock: time) -> datetime:
    return datetime.combine(day, clock, tzinfo=NY)


def rule_trading_days(start: date, end: date) -> list[TradingDay]:
    """Trading days in [start, end] from the NYSE rules."""
    days: list[TradingDay] = []
    holidays: dict[date, str] = {}
    early: dict[date, str] = {}
    for year in range(start.year, end.year + 1):
        holidays |= nyse_holidays(year)
        early |= nyse_early_closes(year)
    day = start
    while day <= end:
        if day.weekday() < 5 and day not in holidays:
            is_early = day in early
            days.append(
                TradingDay(
                    day=day,
                    open=_at(day, REGULAR_OPEN),
                    close=_at(day, EARLY_CLOSE if is_early else REGULAR_CLOSE),
                    extended_open=_at(day, EXTENDED_OPEN),
                    extended_close=_at(
                        day, EARLY_EXTENDED_CLOSE if is_early else EXTENDED_CLOSE
                    ),
                )
            )
        day += timedelta(days=1)
    return days


def parse_alpaca_calendar(rows: list[dict]) -> list[TradingDay]:
    """Alpaca `/v2/calendar` rows -> TradingDay. Malformed rows are skipped."""

    # Parses "0930" or "09:30" into a time.
    def hhmm(value: str) -> time:
        digits = value.replace(":", "")
        return time(int(digits[:2]), int(digits[2:4]))

    days: list[TradingDay] = []
    for row in rows:
        try:
            day = date.fromisoformat(row["date"])
            close = hhmm(row["close"])
            # Alpaca reports 20:00 even on early-close days; the extended
            # session there actually ends at 17:00.
            ext_close = hhmm(row.get("session_close") or "2000")
            if close < REGULAR_CLOSE:
                ext_close = min(ext_close, EARLY_EXTENDED_CLOSE)
            days.append(
                TradingDay(
                    day=day,
                    open=_at(day, hhmm(row["open"])),
                    close=_at(day, close),
                    extended_open=_at(day, hhmm(row.get("session_open") or "0400")),
                    extended_close=_at(day, ext_close),
                )
            )
        except (KeyError, ValueError, TypeError):
            continue
    days.sort(key=lambda d: d.day)
    return days


# --------------------------------------------------------- session state ---


def _segments(days: list[TradingDay], start: datetime, end: datetime) -> list[Segment]:
    """Contiguous state segments covering [start, end], in UTC."""
    marks: list[tuple[datetime, str]] = []
    for d in days:
        marks += [
            (d.extended_open, "pre_market"),
            (d.open, "regular"),
            (d.close, "after_hours"),
            (d.extended_close, "closed"),
        ]
    marks = sorted((m.astimezone(timezone.utc), s) for m, s in marks)
    segments: list[Segment] = []
    cursor, state = start, "closed"
    for moment, next_state in marks:
        if moment <= start:
            state = next_state
            continue
        if moment > end:
            break
        if moment > cursor:
            segments.append(Segment(cursor, moment, state))
        cursor, state = moment, next_state
    if cursor < end:
        segments.append(Segment(cursor, end, state))
    return segments


def _offsets(start: datetime, end: datetime) -> list[OffsetSpan]:
    """New York UTC offsets across [start, end], one span per DST regime."""
    spans: list[OffsetSpan] = []
    probe = start
    while probe < end:
        local = probe.astimezone(NY)
        offset = int(local.utcoffset().total_seconds())
        if not spans or spans[-1].offset_seconds != offset:
            spans.append(OffsetSpan(probe, offset, local.tzname() or ""))
        probe += timedelta(hours=1)
    return spans


def session_state(
    days: list[TradingDay], now: datetime, *, source: str, horizon_days: int = 8
) -> SessionState:
    """Where the market stands at `now`, plus a timeline the client can tick
    through locally (so the clock needs no further requests until it ends)."""
    now = now.astimezone(timezone.utc)
    local_today = now.astimezone(NY).date()
    by_day = {d.day: d for d in days}
    today = by_day.get(local_today)

    if today and today.open <= now < today.close:
        state = "regular"
    elif today and today.extended_open <= now < today.open:
        state = "pre_market"
    elif today and today.close <= now < today.extended_close:
        state = "after_hours"
    else:
        state = "closed"

    closed_reason = name = None
    if today is None:
        name = holiday_name(local_today)
        if local_today.weekday() >= 5:
            closed_reason = "weekend"
        else:
            closed_reason = "holiday"
            name = name or "Special closure"
    elif state == "closed":
        closed_reason = "overnight"

    past = [d for d in days if d.close <= now]
    future_opens = [d.open for d in days if d.open > now]
    future_closes = [d.close for d in days if d.close > now]
    end = now + timedelta(days=horizon_days)
    return SessionState(
        now=now,
        state=state,
        closed_reason=closed_reason,
        holiday_name=name,
        today=today,
        last_completed=past[-1] if past else None,
        next_open=min(future_opens) if future_opens else None,
        next_close=min(future_closes) if future_closes else None,
        segments=_segments(days, now, end),
        offsets=_offsets(now, end),
        trading_days=[
            d for d in days if now - timedelta(days=7) <= d.close and d.open <= end
        ],
        source=source,
        closures=_closures(
            by_day, local_today - timedelta(days=7), end.astimezone(NY).date()
        ),
    )


# Weekdays the exchange is closed within [start, end], with the reason.
def _closures(
    by_day: dict[date, TradingDay], start: date, end: date
) -> tuple[tuple[date, str], ...]:
    found: list[tuple[date, str]] = []
    day = start
    while day <= end:
        if day.weekday() < 5 and day not in by_day:
            found.append((day, holiday_name(day) or "Special closure"))
        day += timedelta(days=1)
    return tuple(found)


# Whether the regular session (9:30-16:00 ET) is open at `now`.
def is_regular_session(days: list[TradingDay], now: datetime) -> bool:
    return session_state(days, now, source="", horizon_days=0).state == "regular"


async def load_session(market_data, now: datetime | None = None) -> SessionState:
    """Session state from the market-data service's calendar.

    The window is date-aligned so the provider response stays cacheable for
    the whole day.
    """
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(NY).date()
    days, source = await market_data.get_trading_calendar(
        today - timedelta(days=14), today + timedelta(days=21)
    )
    return session_state(days, now, source=source)
