"""Market overview, daily briefing, needs-attention items and their routes."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from app.domain import utcnow
from app.pipeline.briefing import attention_items, briefing_sentences, build_briefing
from app.pipeline.market_overview import indicator_from_snapshot
from app.pipeline.outlook import (
    Headline,
    HorizonOutlook,
    TickerOutlook,
    Warning,
)
from app.services.base import FilingEvent, MarketSnapshot, ScheduledEarnings

NOW = datetime(2026, 12, 4, 21, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 4)


def horizon(key="day", direction="bullish", warnings=()):
    return HorizonOutlook(
        key=key,
        label={"day": "Next day", "week": "Next week", "month": "Next month"}[key],
        days={"day": 1, "week": 5, "month": 21}[key],
        direction=direction,
        score=40 if direction == "bullish" else -40 if direction == "bearish" else 0,
        strength="moderate",
        summary="",
        factors=[],
        track_record=None,
        warnings=list(warnings),
    )


def outlook(ticker, change=0.5, **kw):
    base = TickerOutlook(
        ticker=ticker,
        name=f"{ticker} Inc",
        as_of=NOW,
        session_date=TODAY,
        market_open=False,
        price=100.0,
        change_pct=change,
        horizons=[horizon("day"), horizon("week"), horizon("month")],
        headlines=[],
        upcoming_earnings=None,
        notes=[],
    )
    return replace(base, **kw)


def snapshot(**kw):
    base = MarketSnapshot(
        ticker="SPY",
        price=101.0,
        bid=None,
        ask=None,
        day_open=None,
        day_high=None,
        day_low=None,
        day_volume=None,
        prev_close=100.0,
        as_of=NOW,
        feed="iex",
        realtime=True,
        delay_minutes=0,
        coverage="IEX exchange only",
        day_close=99.0,
    )
    return replace(base, **kw)


# --- overview -----------------------------------------------------------------


def test_closed_market_uses_session_close_not_a_late_trade():
    i = indicator_from_snapshot(
        "sp500",
        "S&P 500",
        "SPY",
        "proxy",
        snapshot(),
        market_open=False,
        provider="alpaca",
    )
    assert i.value == 99.0 and i.change_pct == pytest.approx(-1.0)
    assert i.basis == "last session" and i.data_label == "Last session close"


def test_open_market_uses_latest_trade_and_labels_the_feed():
    i = indicator_from_snapshot(
        "sp500",
        "S&P 500",
        "SPY",
        "proxy",
        snapshot(),
        market_open=True,
        provider="alpaca",
    )
    assert i.value == 101.0 and i.change_pct == pytest.approx(1.0)
    assert i.data_label == "Real-time, IEX exchange only"
    delayed = indicator_from_snapshot(
        "sp500",
        "S&P 500",
        "SPY",
        "proxy",
        snapshot(realtime=False, delay_minutes=15),
        market_open=True,
        provider="alpaca",
    )
    assert delayed.data_label == "Delayed 15 min"


def test_missing_snapshot_is_unavailable_not_invented():
    i = indicator_from_snapshot(
        "vix",
        "Volatility (VIX)",
        "VIXY",
        "proxy",
        None,
        market_open=True,
        provider="alpaca",
    )
    assert i.value is None and i.change_pct is None and i.basis == "unavailable"


def test_mock_provider_is_labelled_simulated():
    i = indicator_from_snapshot(
        "dow",
        "Dow Jones",
        "DIA",
        "proxy",
        snapshot(),
        market_open=False,
        provider="mock",
    )
    assert i.data_label == "Simulated data"


# --- attention ----------------------------------------------------------------


def test_big_moves_unusual_volume_and_reversals_are_flagged():
    outs = {
        "NVDA": outlook("NVDA", change=-7.9, relative_volume=2.4),
        "MU": outlook("MU", change=-4.5),
        "AAPL": outlook("AAPL", change=0.3, relative_volume=1.1),
    }
    previous = {("NVDA", "week"): "bearish", ("AAPL", "day"): "bullish"}
    items = attention_items(outs, previous=previous, filings={}, failed=[], today=TODAY)
    kinds = [(i.kind, i.ticker, i.severity) for i in items]
    assert ("price_move", "NVDA", 3) in kinds
    assert ("price_move", "MU", 2) in kinds
    assert ("unusual_volume", "NVDA", 2) in kinds
    assert ("reversal", "NVDA", 3) in kinds  # bearish -> bullish
    assert not any(t == "AAPL" for _, t, _ in kinds)  # quiet stock, same lean
    assert items[0].severity == 3
    assert [i.severity for i in items] == sorted(
        (i.severity for i in items), reverse=True
    )


def test_neutral_to_lean_is_not_called_a_reversal():
    outs = {"X": outlook("X")}
    items = attention_items(
        outs, previous={("X", "day"): "neutral"}, filings={}, failed=[], today=TODAY
    )
    assert not any(i.kind == "reversal" for i in items)


def test_conflicts_news_filings_earnings_and_missing_data():
    conflict = Warning("news_conflict", "warning", "News reads negative.")
    outs = {
        "A": outlook(
            "A",
            horizons=[horizon("week", warnings=[conflict])],
            headlines=[
                Headline(
                    "A plunges", NOW - timedelta(hours=1), "u1", "alpaca", "negative"
                ),
                Headline(
                    "A faces probe",
                    NOW - timedelta(hours=2),
                    "u2",
                    "finnhub",
                    "negative",
                ),
            ],
            upcoming_earnings=ScheduledEarnings(
                "A", TODAY + timedelta(days=1), "amc", "Q4"
            ),
        ),
        "B": outlook("B", price=None),
    }
    filing = FilingEvent(
        "A",
        "8-K",
        ("2.02",),
        "8-K: Results",
        NOW,
        "0000000000-26-000001",
        "https://sec/x",
    )
    items = attention_items(
        outs, previous={}, filings={"A": [filing, filing]}, failed=["C"], today=TODAY
    )
    by_kind = {i.kind: i for i in items}
    assert by_kind["conflict"].detail == "News reads negative."
    assert by_kind["news"].severity == 2 and by_kind["news"].url == "u1"
    assert by_kind["earnings"].title == "A reports earnings tomorrow"
    assert by_kind["filing"].url == "https://sec/x"
    assert sum(1 for i in items if i.kind == "filing") == 1  # de-duplicated
    missing = {i.ticker for i in items if i.kind == "missing_data"}
    assert missing == {"B", "C"}


# --- briefing -----------------------------------------------------------------


def test_briefing_states_only_numbers_it_was_given():
    outs = {
        "NVDA": outlook("NVDA", change=-7.9, industry="Semiconductors"),
        "MU": outlook("MU", change=-4.5, industry="Semiconductors"),
        "AAPL": outlook("AAPL", change=0.3, industry="Technology"),
    }
    overview = [
        indicator_from_snapshot(
            "sp500",
            "S&P 500",
            "SPY",
            "p",
            snapshot(),
            market_open=False,
            provider="alpaca",
        ),
        indicator_from_snapshot(
            "vix",
            "Volatility (VIX)",
            "VIXY",
            "p",
            None,
            market_open=False,
            provider="alpaca",
        ),
    ]
    b = build_briefing(
        outs,
        overview,
        previous={},
        filings={},
        failed=[],
        market_open=False,
        today=TODAY,
    )
    text = " ".join(b.sentences)
    assert "In the last session, the S&P 500 fell 1.0% (measured with ETFs)." in text
    assert (
        "Your biggest mover was NVDA, down 7.9%; 1 of your 3 stocks rose and 2 fell."
        in text
    )
    assert (
        "Semiconductors industry (NVDA and MU) came under selling pressure, averaging -6.2%"
        in text
    )
    assert "VIX" not in text  # unavailable data is skipped, not invented
    assert b.sentences[-1].endswith("need your attention.")


def test_briefing_with_nothing_happening():
    outs = {"AAPL": outlook("AAPL", change=0.2)}
    sentences = briefing_sentences(outs, [], [], market_open=True)
    assert sentences[-1] == "Nothing in your watchlist needs urgent attention."
    assert not any("S&P" in s for s in sentences)


def test_empty_watchlist_briefing_is_empty_apart_from_market():
    assert briefing_sentences({}, [], [], market_open=False) == []


# --- routes -------------------------------------------------------------------


async def register(client):
    r = await client.post(
        "/auth/register", json={"email": "d@example.com", "password": "password123"}
    )
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def test_overview_route_labels_every_proxy(api):
    client, _, _ = api
    assert (await client.get("/market/overview")).status_code == 401
    headers = await register(client)
    body = (await client.get("/market/overview", headers=headers)).json()
    assert [i["symbol"] for i in body] == ["SPY", "QQQ", "DIA", "VIXY"]
    assert all(i["proxy"] for i in body)
    assert "not the VIX index" in body[3]["proxy"]
    assert all(i["data_label"] == "Simulated data" for i in body)


async def test_summary_route_and_reversal_history(api):
    client, factory, _ = api
    headers = await register(client)
    assert (await client.get("/dashboard/summary")).status_code == 401
    empty = (await client.get("/dashboard/summary", headers=headers)).json()
    assert empty["attention"] == [] and len(empty["overview"]) == 4

    await client.post("/watchlist", headers=headers, json={"ticker": "AAPL"})
    body = (await client.get("/dashboard/summary", headers=headers)).json()
    assert body["briefing"]
    from sqlalchemy import select

    from app.db.models import OutlookHistoryRow

    async with factory() as session:
        rows = (await session.scalars(select(OutlookHistoryRow))).all()
        assert {r.horizon for r in rows} == {"day", "week", "month"}
        # Pretend yesterday's read was the opposite, to force a reversal.
        today_rows = {r.horizon: r for r in rows}
        day = today_rows["day"]
        # The mock series gives AAPL a directional next-day read; assert it so
        # this test cannot silently skip the reversal check.
        assert day.direction in ("bullish", "bearish")
        if True:
            session.add(
                OutlookHistoryRow(
                    ticker="AAPL",
                    horizon="day",
                    session_date=day.session_date - timedelta(days=1),
                    direction="bearish" if day.direction == "bullish" else "bullish",
                    score=0,
                )
            )
            await session.commit()
            again = (await client.get("/dashboard/summary", headers=headers)).json()
            assert any(a["kind"] == "reversal" for a in again["attention"])
    # The second call updated rows in place rather than duplicating them.
    async with factory() as session:
        rows = (await session.scalars(select(OutlookHistoryRow))).all()
        assert len({(r.horizon, r.session_date) for r in rows}) == len(rows)
    assert utcnow()
