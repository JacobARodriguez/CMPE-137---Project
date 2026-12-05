"""Exchange calendar: NYSE rules, DST, session states, timeline, sources."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app.config import Settings
from app.services import http as http_module
from app.services.exchange_calendar import (
    NY,
    load_session,
    nyse_early_closes,
    nyse_holidays,
    parse_alpaca_calendar,
    rule_trading_days,
    session_state,
)
from app.services.http import install_test_transport, reset_http_clients
from app.services.real import AlpacaMarketData
from app.services.registry import build_services


@pytest.fixture(autouse=True)
def fast_http(monkeypatch):
    monkeypatch.setattr(http_module, "RETRY_BASE_SECONDS", 0.0)
    reset_http_clients()
    yield
    reset_http_clients()


def ny(y, m, d, hh, mm=0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=NY)


DAYS = rule_trading_days(date(2026, 1, 1), date(2027, 12, 31))


def state_at(moment: datetime):
    return session_state(DAYS, moment, source="rules")


# --- rules ------------------------------------------------------------------


def test_2026_nyse_holidays():
    assert sorted(nyse_holidays(2026)) == [
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 4, 3),  # Good Friday (Easter is April 5)
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),  # July 4 is a Saturday: observed Friday
        date(2026, 9, 7),
        date(2026, 11, 26),
        date(2026, 12, 25),
    ]


def test_2027_weekend_holidays_shift_to_the_nearest_weekday():
    holidays = nyse_holidays(2027)
    assert holidays[date(2027, 3, 26)] == "Good Friday"  # Easter March 28
    assert holidays[date(2027, 6, 18)] == "Juneteenth"  # Saturday -> Friday
    assert holidays[date(2027, 7, 5)] == "Independence Day"  # Sunday -> Monday
    assert holidays[date(2027, 12, 24)] == "Christmas Day"  # Saturday -> Friday


def test_saturday_new_years_day_is_not_observed_on_friday():
    # Jan 1 2028 is a Saturday; NYSE stays open on Friday Dec 31 2027.
    assert date(2027, 12, 31) not in nyse_holidays(2027)
    assert not any(d.month == 12 and d.day == 31 for d in nyse_holidays(2027))
    assert date(2027, 12, 31) in {d.day for d in DAYS}


def test_early_closes():
    assert sorted(nyse_early_closes(2026)) == [date(2026, 11, 27), date(2026, 12, 24)]
    # 2025: July 3 (Thursday) is an early close too.
    assert date(2025, 7, 3) in nyse_early_closes(2025)
    # 2027: Dec 24 is the observed Christmas holiday, so not an early close.
    assert date(2027, 12, 24) not in nyse_early_closes(2027)


def test_early_close_day_closes_at_1pm_with_after_hours_until_5pm():
    black_friday = next(d for d in DAYS if d.day == date(2026, 11, 27))
    assert black_friday.early_close
    assert black_friday.close == ny(2026, 11, 27, 13)
    assert black_friday.extended_close == ny(2026, 11, 27, 17)


# --- time zone ----------------------------------------------------------------


def test_open_is_1430z_in_winter_and_1330z_in_summer():
    winter = next(d for d in DAYS if d.day == date(2026, 1, 5))
    summer = next(d for d in DAYS if d.day == date(2026, 7, 6))
    assert winter.open.astimezone(timezone.utc).hour == 14
    assert summer.open.astimezone(timezone.utc).hour == 13
    assert winter.open.astimezone(timezone.utc).minute == 30


def test_offsets_follow_daylight_saving_transitions():
    # DST starts 2026-03-08 at 2:00 local (07:00 UTC).
    s = session_state(
        DAYS, datetime(2026, 3, 6, 12, tzinfo=timezone.utc), source="rules"
    )
    assert [(o.offset_seconds, o.abbreviation) for o in s.offsets] == [
        (-5 * 3600, "EST"),
        (-4 * 3600, "EDT"),
    ]
    switch = s.offsets[1].start
    assert datetime(2026, 3, 8, 6, tzinfo=timezone.utc) < switch
    assert switch <= datetime(2026, 3, 8, 8, tzinfo=timezone.utc)


# --- session states -------------------------------------------------------------


@pytest.mark.parametrize(
    "moment,state,reason",
    [
        (ny(2026, 12, 7, 3, 59), "closed", "overnight"),
        (ny(2026, 12, 7, 4, 0), "pre_market", None),
        (ny(2026, 12, 7, 9, 29), "pre_market", None),
        (ny(2026, 12, 7, 9, 30), "regular", None),
        (ny(2026, 12, 7, 15, 59), "regular", None),
        (ny(2026, 12, 7, 16, 0), "after_hours", None),
        (ny(2026, 12, 7, 20, 0), "closed", "overnight"),
        (ny(2026, 12, 5, 11, 0), "closed", "weekend"),
        (ny(2026, 11, 26, 11, 0), "closed", "holiday"),
        (ny(2026, 11, 27, 12, 59), "regular", None),  # early-close day
        (ny(2026, 11, 27, 13, 0), "after_hours", None),
        (ny(2026, 11, 27, 17, 0), "closed", "overnight"),
        (ny(2026, 7, 6, 10, 0), "regular", None),  # summer (EDT)
    ],
)
def test_session_state_at_each_boundary(moment, state, reason):
    s = state_at(moment)
    assert (s.state, s.closed_reason) == (state, reason)


def test_holiday_is_named():
    s = state_at(ny(2026, 11, 26, 11))
    assert s.holiday_name == "Thanksgiving Day"


def test_next_open_skips_weekend_and_holiday():
    # Friday Jan 16 2026 after the close -> MLK Monday closed -> Tuesday.
    s = state_at(ny(2026, 1, 16, 18))
    assert s.next_open == ny(2026, 1, 20, 9, 30)
    assert s.last_completed.day == date(2026, 1, 16)


def test_last_completed_session_on_a_weekend_is_friday():
    s = state_at(ny(2026, 12, 5, 6))
    assert s.last_completed.day == date(2026, 12, 4)
    assert s.next_open == ny(2026, 12, 7, 9, 30)
    assert s.next_close == ny(2026, 12, 7, 16)


def test_segments_are_contiguous_and_agree_with_session_state():
    start = ny(2026, 11, 24, 12)
    s = state_at(start)
    assert s.segments[0].start == start.astimezone(timezone.utc)
    for a, b in zip(s.segments, s.segments[1:]):
        assert a.end == b.start and a.state != b.state
    assert s.segments[-1].end == start.astimezone(timezone.utc) + timedelta(days=8)
    # Every 17 minutes over 8 days, the timeline matches a fresh computation.
    probe = start.astimezone(timezone.utc)
    while probe < s.segments[-1].end:
        seg = next(x for x in s.segments if x.start <= probe < x.end)
        assert seg.state == state_at(probe).state, probe
        probe += timedelta(minutes=17)


# --- sources ----------------------------------------------------------------


def test_alpaca_rows_parse_and_clamp_after_hours_on_early_close_days():
    rows = [
        {
            "date": "2026-11-27",
            "open": "09:30",
            "close": "13:00",
            "session_open": "0400",
            "session_close": "2000",
        },
        {
            "date": "2026-11-30",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        },
        {"date": "garbage"},
        {"open": "09:30"},
    ]
    days = parse_alpaca_calendar(rows)
    assert [d.day for d in days] == [date(2026, 11, 27), date(2026, 11, 30)]
    assert days[0].extended_close == ny(2026, 11, 27, 17)
    assert days[1].extended_close == ny(2026, 11, 30, 20)


async def test_alpaca_calendar_is_used_and_marks_special_closures():
    # Alpaca omits a weekday the rules think is open: an unscheduled closure.
    rows = [
        {"date": d.day.isoformat(), "open": "09:30", "close": "16:00"}
        for d in rule_trading_days(date(2025, 1, 1), date(2025, 1, 31))
        if d.day != date(2025, 1, 9)
    ]
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=rows))
    client = AlpacaMarketData("k", "s")
    s = await load_session(client, ny(2025, 1, 9, 11))
    assert s.source == "alpaca"
    assert (s.state, s.closed_reason, s.holiday_name) == (
        "closed",
        "holiday",
        "Special closure",
    )


async def test_calendar_falls_back_to_rules_when_alpaca_fails():
    install_test_transport("alpaca", lambda r: httpx.Response(503, text="down"))
    client = AlpacaMarketData("k", "s")
    s = await load_session(client, ny(2026, 12, 7, 10))
    assert s.source == "rules" and s.state == "regular"


async def test_mock_mode_uses_the_published_rules():
    services = build_services(Settings(_env_file=None))
    s = await load_session(services.market_data, ny(2026, 12, 25, 12))
    assert s.source == "rules" and s.holiday_name == "Christmas Day"


# --- route ------------------------------------------------------------------


async def test_session_route(api):
    client, _, _ = api
    assert (await client.get("/market/session")).status_code == 401
    token = (
        await client.post(
            "/auth/register", json={"email": "c@example.com", "password": "password123"}
        )
    ).json()["access_token"]
    body = (
        await client.get(
            "/market/session", headers={"Authorization": f"Bearer {token}"}
        )
    ).json()
    assert body["timezone"] == "America/New_York"
    assert body["state"] in {"regular", "pre_market", "after_hours", "closed"}
    assert body["source"] == "rules"
    assert body["segments"] and body["offsets"] and body["trading_days"]
    assert body["valid_until"] == body["segments"][-1]["end"]


def test_closures_in_the_window_are_named():
    s = state_at(ny(2026, 11, 25, 7))
    assert (date(2026, 11, 26), "Thanksgiving Day") in s.closures
    assert all(d.weekday() < 5 for d, _ in s.closures)
