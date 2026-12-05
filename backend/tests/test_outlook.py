"""Outlook engine: indicators, scoring, track record, context, and the route."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app.config import Settings, get_settings
from app.db.models import AlertRow
from app.domain import Bar, utcnow
from app.main import app
from app.pipeline import outlook as engine
from app.pipeline.outlook import (
    OutlookInputs,
    _chart_factors,
    _Series,
    build_outlook,
    compute_outlook,
    ema_series,
    headline_tone,
    is_market_open,
    rsi_series,
)
from app.services import http as http_module
from app.services.base import (
    EarningsSurprise,
    InsiderTransaction,
    NewsItem,
    ScheduledEarnings,
)
from app.services.http import install_test_transport, reset_http_clients
from app.services.real import AlpacaMarketData
from app.services.registry import build_services

# Saturday 2026-12-05 18:00 UTC: market closed.
SATURDAY = datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)
# Thursday 2026-12-03 16:00 UTC = 11:00 ET: market open.
THURSDAY_OPEN = datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fast_http(monkeypatch):
    monkeypatch.setattr(http_module, "RETRY_BASE_SECONDS", 0.0)
    reset_http_clients()
    yield
    reset_http_clients()


def daily(
    closes: list[float], *, end: date = date(2026, 12, 4), volume=1e6
) -> list[Bar]:
    """One bar per weekday ending on `end`, with a small range around close."""
    days: list[date] = []
    day = end
    while len(days) < len(closes):
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    bars = []
    previous = closes[0]
    for d, close in zip(days, closes):
        ts = datetime(d.year, d.month, d.day, 5, tzinfo=timezone.utc)
        high = max(previous, close) * 1.002
        low = min(previous, close) * 0.998
        bars.append(
            Bar(ts=ts, open=previous, high=high, low=low, close=close, volume=volume)
        )
        previous = close
    return bars


def trend(n: int, daily_pct: float, start: float = 100.0) -> list[float]:
    return [start * (1 + daily_pct) ** i for i in range(n)]


def wavy_trend(n: int, daily_pct: float) -> list[float]:
    """A trend with regular pullbacks, so not every day moves the same way."""
    return [
        100.0 * (1 + daily_pct) ** i * (1 + 0.01 * math.sin(i * 1.3)) for i in range(n)
    ]


def inputs(**changes) -> OutlookInputs:
    base = OutlookInputs(ticker="TEST", now=SATURDAY, name="Test Corp")
    for key, value in changes.items():
        setattr(base, key, value)
    return base


def horizon(result, key):
    return next(h for h in result.horizons if h.key == key)


# --- indicators -------------------------------------------------------------


def test_ema_is_seeded_with_the_simple_average_then_smooths():
    values = [1.0, 2.0, 3.0, 4.0, 5.0]
    out = ema_series(values, 3)
    assert out[:2] == [None, None]
    assert out[2] == pytest.approx(2.0)
    assert out[3] == pytest.approx(0.5 * 4 + 0.5 * 2.0)
    assert out[4] == pytest.approx(0.5 * 5 + 0.5 * 3.0)


def test_rsi_extremes():
    assert rsi_series(trend(30, 0.01), 14)[-1] == pytest.approx(100.0)
    assert rsi_series(trend(30, -0.01), 14)[-1] == pytest.approx(0.0)
    assert rsi_series([5.0] * 30, 14)[-1] == pytest.approx(50.0)


@pytest.mark.parametrize(
    "fn", [lambda v: ema_series(v, 10), lambda v: rsi_series(v, 14)]
)
def test_indicators_never_look_ahead(fn):
    values = wavy_trend(120, 0.002)
    full = fn(values)
    for cut in (30, 60, 90):
        assert fn(values[:cut]) == full[:cut]


def test_chart_factors_at_a_past_day_ignore_later_bars():
    bars = daily(wavy_trend(260, 0.002))
    full = _Series.of(bars)
    for i in (60, 150, 230):
        truncated = _Series.of(bars[: i + 1])
        for key in ("day", "week", "month"):
            assert _chart_factors(full, i, key) == _chart_factors(truncated, i, key)


# --- direction --------------------------------------------------------------


def test_a_steady_uptrend_reads_bullish_on_every_horizon():
    result = compute_outlook(inputs(daily=daily(wavy_trend(300, 0.003))))
    assert [h.direction for h in result.horizons] == ["bullish"] * 3


def test_a_steady_downtrend_reads_bearish_on_every_horizon():
    result = compute_outlook(inputs(daily=daily(wavy_trend(300, -0.003))))
    assert [h.direction for h in result.horizons] == ["bearish"] * 3


def test_a_flat_market_reads_neutral():
    result = compute_outlook(inputs(daily=daily([100.0] * 300)))
    assert [h.direction for h in result.horizons] == ["neutral"] * 3
    assert all(h.strength == "mixed" for h in result.horizons)
    assert all(h.track_record is None for h in result.horizons)


def test_factor_contributions_add_up_to_the_score():
    result = compute_outlook(
        inputs(
            daily=daily(wavy_trend(300, 0.002)),
            news=[
                (NewsItem("TEST", "Test Corp beats estimates", "", SATURDAY), "alpaca")
            ],
        )
    )
    for h in result.horizons:
        assert sum(f.contribution for f in h.factors) == pytest.approx(h.score, abs=1.0)
        assert -100 <= h.score <= 100
        assert h.factors == sorted(
            h.factors, key=lambda f: abs(f.contribution), reverse=True
        )


def test_summary_names_the_direction_and_the_main_reasons():
    result = compute_outlook(inputs(daily=daily(wavy_trend(300, 0.003))))
    week = horizon(result, "week")
    assert week.summary.startswith("Leaning bullish for the next week.")
    assert week.factors[0].detail in week.summary


def test_overbought_counts_against_a_bullish_week():
    closes = [100.0] * 280 + trend(20, 0.02, 100.0)  # a sharp 20-day run-up
    week = horizon(compute_outlook(inputs(daily=daily(closes))), "week")
    stretched = next(f for f in week.factors if f.name == "Stretched?")
    assert stretched.contribution < 0
    assert "risen fast" in stretched.detail


# --- track record -----------------------------------------------------------


def test_track_record_reports_hit_rate_and_base_rate():
    result = compute_outlook(inputs(daily=daily(wavy_trend(300, 0.003))))
    record = horizon(result, "week").track_record
    assert record.direction == "bullish"
    assert record.samples >= engine.MIN_TRACK_SAMPLES
    assert 0.0 <= record.hit_rate <= 1.0
    assert 0.0 <= record.base_rate <= 1.0
    assert "Past results do not guarantee" in record.summary


def test_track_record_matches_a_hand_count():
    bars = daily(wavy_trend(260, 0.002))
    s = _Series.of(bars)
    days, key = 5, "week"
    today = engine._direction(engine._score(_chart_factors(s, len(bars) - 1, key)))
    samples = hits = 0
    for i in range(engine._TRACK_WARMUP[key], len(bars) - 1 - days + 1):
        if engine._direction(engine._score(_chart_factors(s, i, key))) == today:
            samples += 1
            up = s.close[i + days] > s.close[i]
            hits += up if today == "bullish" else s.close[i + days] < s.close[i]
    record = engine._track_record(s, key, days)
    assert record.samples == samples
    assert record.hit_rate == pytest.approx(hits / samples, abs=1e-4)


def test_short_history_says_there_is_too_little_to_judge():
    result = compute_outlook(inputs(daily=daily(trend(30, 0.004))))
    record = horizon(result, "day").track_record
    assert record is not None and record.hit_rate is None
    assert "too few" in record.summary
    assert any("Only 30 days of price history" in n for n in result.notes)


# --- price, session and market hours ----------------------------------------


def test_market_hours():
    assert is_market_open(THURSDAY_OPEN)
    assert not is_market_open(SATURDAY)
    assert not is_market_open(
        datetime(2026, 12, 3, 13, 0, tzinfo=timezone.utc)
    )  # 8am ET
    assert not is_market_open(datetime(2026, 12, 3, 21, 30, tzinfo=timezone.utc))


def test_closed_market_reads_the_last_session_and_says_so():
    result = compute_outlook(inputs(daily=daily(trend(300, 0.001))))
    assert result.market_open is False
    assert result.session_date == date(2026, 12, 4)
    assert any(
        "market is closed" in n and "Fri Dec 04, 2026" in n for n in result.notes
    )
    closes = trend(300, 0.001)
    assert result.price == pytest.approx(closes[-1], rel=1e-6)
    assert result.change_pct == pytest.approx(0.1, abs=0.01)


def test_open_market_is_flagged_as_partial_and_delayed():
    bars = daily(trend(300, 0.001), end=date(2026, 12, 3))
    result = compute_outlook(inputs(daily=bars, now=THURSDAY_OPEN))
    assert result.market_open is True
    assert any("partial" in n and "delayed" in n for n in result.notes)


def test_fresher_intraday_session_uses_yesterdays_close_for_change():
    bars = daily(trend(300, 0.0), end=date(2026, 12, 2))  # daily cache lags a day
    minute = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)
    intraday = [Bar(ts=minute, open=100, high=103, low=99, close=102, volume=10)]
    result = compute_outlook(inputs(daily=bars, intraday=intraday, now=THURSDAY_OPEN))
    assert result.price == 102
    assert result.change_pct == pytest.approx(2.0)
    assert result.session_date == date(2026, 12, 3)


def test_vwap_factor_reads_the_last_session_only():
    start = datetime(2026, 12, 4, 14, 30, tzinfo=timezone.utc)
    old = [
        Bar(ts=start - timedelta(days=1), open=1, high=1, low=1, close=1, volume=1e9)
    ]
    session = [
        Bar(
            ts=start + timedelta(minutes=m),
            open=100,
            high=100,
            low=100,
            close=100 + (2 if m == 59 else 0),
            volume=1000,
        )
        for m in range(60)
    ]
    raw = engine._vwap_factor(old + session)
    assert raw is not None and raw[1] > 0 and "above" in raw[3]


# --- context: news, earnings, insiders, upcoming earnings --------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Apple beats estimates and raises guidance", 1.0),
        ("Apple Reportedly Delays iPhone 18 Production Amid Rising Costs", -1.0),
        ("Apple to hold event on Tuesday", 0.0),
        ("Chipmaker surges despite lawsuit", 0.0),
    ],
)
def test_headline_tone(text, expected):
    assert headline_tone(text) == pytest.approx(expected)


def test_news_is_deduplicated_across_providers_and_toned():
    news = [
        (
            NewsItem(
                "TEST", "Test Corp beats estimates", "", SATURDAY - timedelta(hours=1)
            ),
            "alpaca",
        ),
        (
            NewsItem(
                "TEST", "Test  Corp BEATS estimates", "", SATURDAY - timedelta(hours=2)
            ),
            "finnhub",
        ),
        (
            NewsItem(
                "TEST", "Test Corp faces probe", "", SATURDAY - timedelta(hours=3)
            ),
            "finnhub",
        ),
        (NewsItem("TEST", "Old story", "", SATURDAY - timedelta(days=30)), "finnhub"),
    ]
    result = compute_outlook(inputs(daily=daily([100.0] * 300), news=news))
    assert [(h.provider, h.tone) for h in result.headlines[:2]] == [
        ("alpaca", "positive"),
        ("finnhub", "negative"),
    ]
    day_news = next(f for f in horizon(result, "day").factors if f.name == "News tone")
    assert "1 read positive and 1 negative" in day_news.detail
    assert day_news.contribution == 0


def test_bad_news_pulls_a_flat_chart_bearish_for_the_next_day():
    news = [
        (
            NewsItem("TEST", f"Test Corp {w}", "", SATURDAY - timedelta(hours=h)),
            "alpaca",
        )
        for h, w in enumerate(["plunges", "warns of weak demand", "faces lawsuit"])
    ]
    result = compute_outlook(inputs(daily=daily([100.0] * 300), news=news))
    assert horizon(result, "day").direction == "bearish"


def test_recent_earnings_beat_and_old_earnings_ignored():
    beat = EarningsSurprise("TEST", "2026Q3", 1.2, 1.0, SATURDAY - timedelta(days=2))
    old = EarningsSurprise("TEST", "2026Q2", 0.5, 1.0, SATURDAY - timedelta(days=40))
    result = compute_outlook(inputs(daily=daily([100.0] * 300), earnings=[beat, old]))
    factor = next(
        f for f in horizon(result, "day").factors if f.name == "Latest earnings"
    )
    assert factor.contribution > 0 and "beat expectations by 20.0%" in factor.detail


def test_insider_selling_counts_half_as_much_as_buying():
    buy = InsiderTransaction("TEST", "CEO", True, 500_000, SATURDAY - timedelta(days=3))
    sell = replace(buy, is_purchase=False)
    flat = daily([100.0] * 300)
    bought = horizon(compute_outlook(inputs(daily=flat, insiders=[buy])), "week")
    sold = horizon(compute_outlook(inputs(daily=flat, insiders=[sell])), "week")
    b = next(f for f in bought.factors if f.name == "Insider trades").contribution
    s = next(f for f in sold.factors if f.name == "Insider trades").contribution
    assert b > 0 and s < 0
    assert abs(s) == pytest.approx(abs(b) / 2, abs=0.1)
    # The next-day horizon does not use insider trades.
    assert not any(
        f.name == "Insider trades"
        for f in horizon(
            compute_outlook(inputs(daily=flat, insiders=[buy])), "day"
        ).factors
    )


def test_upcoming_earnings_is_reported_with_a_caution():
    upcoming = [
        ScheduledEarnings("TEST", date(2026, 12, 20), "amc", "2027Q1", 1.5),
        ScheduledEarnings("TEST", date(2026, 12, 1), "bmo", "2026Q4"),  # past
    ]
    result = compute_outlook(inputs(daily=daily([100.0] * 300), upcoming=upcoming))
    assert result.upcoming_earnings.report_date == date(2026, 12, 20)
    assert any("Dec 20" in n and "move sharply" in n for n in result.notes)


def test_no_data_at_all_still_returns_a_neutral_outlook():
    result = compute_outlook(inputs())
    assert [h.direction for h in result.horizons] == ["neutral"] * 3
    assert result.price is None and result.headlines == []
    assert any("No price history" in n for n in result.notes)
    assert "Not financial advice" in result.disclaimer


# --- gathering --------------------------------------------------------------


async def test_build_outlook_survives_a_failing_provider():
    services = build_services(Settings(_env_file=None))

    class Broken:
        def __getattr__(self, name):
            async def fail(*args, **kwargs):
                raise RuntimeError("down")

            return fail

    broken = replace(services, fundamentals=Broken())
    result = await build_outlook("AAPL", broken, now=SATURDAY)
    assert len(result.horizons) == 3
    assert any(
        n.startswith("Could not load:") and "earnings" in n for n in result.notes
    )
    assert result.name == ""


async def test_build_outlook_in_mock_mode_uses_every_source():
    services = build_services(Settings(_env_file=None))
    result = await build_outlook("AAPL", services)
    assert result.name == "AAPL Mock Corp."
    assert result.price is not None and len(result.horizons) == 3
    assert not any(n.startswith("Could not load") for n in result.notes)


async def test_alpaca_daily_bars_request_adjusted_daily_history():
    calls = []

    def respond(request):
        calls.append(request)
        rows = [
            {
                "t": f"2026-11-{d:02d}T05:00:00Z",
                "o": 1,
                "h": 2,
                "l": 0.5,
                "c": 1.5,
                "v": 10,
            }
            for d in range(2, 28)
        ]
        return httpx.Response(200, json={"bars": rows})

    install_test_transport("alpaca", respond)
    client = AlpacaMarketData("k", "s")
    client.configure(feed="iex", delay_minutes=16, cache_ttl=0.0)
    bars = await client.get_daily_bars("AAPL", 10)
    assert len(bars) == 10 and bars[-1].ts.day == 27
    params = calls[0].url.params
    assert params["timeframe"] == "1Day" and params["adjustment"] == "all"
    assert await client.get_daily_bars("../x", 10) == []


async def test_alpaca_daily_bars_degrade_to_empty():
    install_test_transport("alpaca", lambda r: httpx.Response(500, text="down"))
    client = AlpacaMarketData("k", "s")
    assert await client.get_daily_bars("AAPL", 10) == []


# --- route ------------------------------------------------------------------


async def register(client) -> dict:
    response = await client.post(
        "/auth/register", json={"email": "o@example.com", "password": "password123"}
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_outlook_route_requires_auth_and_a_valid_ticker(api):
    client, _, _ = api
    assert (await client.get("/outlook/AAPL")).status_code == 401
    headers = await register(client)
    assert (await client.get("/outlook/AA$PL", headers=headers)).status_code == 422


async def test_outlook_route_in_mock_mode(api):
    client, _, _ = api
    headers = await register(client)
    response = await client.get("/outlook/nvda", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ticker"] == "NVDA"
    assert [h["key"] for h in body["horizons"]] == ["day", "week", "month"]
    assert all(
        h["direction"] in ("bullish", "bearish", "neutral") for h in body["horizons"]
    )
    assert body["providers"] == {
        "market_data": "mock",
        "fundamentals": "mock",
        "filings": "mock",
    }
    assert body["latest_alert"] is None
    assert "Not financial advice" in body["disclaimer"]


async def test_outlook_route_attaches_the_latest_recent_confirmed_alert(api):
    client, factory, _ = api
    headers = await register(client)
    user_id = (await client.get("/auth/me", headers=headers)).json()["id"]
    async with factory() as session:
        for minutes, confidence, status in [(5, 0.6, "confirmed"), (1, 0.9, "pending")]:
            session.add(
                AlertRow(
                    user_id=user_id,
                    ticker="NVDA",
                    direction="bullish",
                    catalyst_type="news",
                    confidence=confidence,
                    status=status,
                    why="fixture",
                    rule_tags=[],
                    created_at=utcnow() - timedelta(minutes=minutes),
                )
            )
        session.add(
            AlertRow(
                user_id=user_id,
                ticker="NVDA",
                direction="bearish",
                catalyst_type="news",
                confidence=0.99,
                status="confirmed",
                why="too old",
                rule_tags=[],
                created_at=utcnow() - timedelta(days=8),
            )
        )
        await session.commit()
    body = (await client.get("/outlook/NVDA", headers=headers)).json()
    assert body["latest_alert"]["confidence"] == 0.6
    assert body["latest_alert"]["direction"] == "bullish"


async def test_outlook_route_reports_real_providers(api):
    client, _, mock_settings = api
    headers = await register(client)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        database_url=mock_settings.database_url,
        alpaca_api_key="k",
        alpaca_api_secret="s",
    )
    install_test_transport(
        "alpaca", lambda r: httpx.Response(200, json={"bars": [], "news": []})
    )
    body = (await client.get("/outlook/AAPL", headers=headers)).json()
    assert body["providers"]["market_data"] == "alpaca"
    assert any("No price history" in n for n in body["notes"])


# --- review fixes: hours, relevance, thin history, reliability --------------


def test_after_hours_trades_do_not_set_the_price_or_vwap():
    bars = daily([100.0] * 300)
    open_utc = datetime(2026, 12, 4, 14, 30, tzinfo=timezone.utc)
    regular = [
        Bar(
            ts=open_utc + timedelta(minutes=m),
            open=100,
            high=100,
            low=100,
            close=100,
            volume=1000,
        )
        for m in range(390)
    ]
    after_hours = [
        Bar(
            ts=open_utc + timedelta(minutes=400 + m),
            open=90,
            high=90,
            low=90,
            close=90,
            volume=5,
        )
        for m in range(30)
    ]
    result = compute_outlook(inputs(daily=bars, intraday=regular + after_hours))
    assert result.price == 100
    vwap = next(
        f for f in horizon(result, "day").factors if f.name == "Average traded price"
    )
    assert vwap.contribution == 0


def test_headlines_that_do_not_mention_the_company_are_ignored():
    news = [
        (
            NewsItem("TEST", "Test Corp plunges on weak guidance", "", SATURDAY),
            "finnhub",
        ),
        (NewsItem("TEST", "TEST shares slump", "", SATURDAY), "alpaca"),
        (NewsItem("TEST", "Bitcoin surges to a record", "", SATURDAY), "finnhub"),
        (NewsItem("TEST", "Best dividend funds to buy", "", SATURDAY), "finnhub"),
    ]
    result = compute_outlook(inputs(daily=daily([100.0] * 300), news=news))
    assert [h.headline for h in result.headlines] == [
        "Test Corp plunges on weak guidance",
        "TEST shares slump",
    ]
    assert any("Ignored 2 headline(s)" in n for n in result.notes)
    assert horizon(result, "day").direction == "bearish"


def test_company_keyword_skips_generic_first_words():
    from app.pipeline.outlook import _mentions_company

    name = "Advanced Micro Devices, Inc."
    assert _mentions_company("Advanced Micro Devices unveils chip", "AMD", name)
    assert _mentions_company("AMD unveils chip", "AMD", name)
    assert not _mentions_company("Advanced robotics stocks rally", "AMD", name)
    # The ticker must stand alone, not be part of a longer word.
    assert not _mentions_company("MUSIC stocks", "MU", "Micron Technology")


def test_a_horizon_without_chart_evidence_makes_no_call():
    sale = InsiderTransaction(
        "TEST", "Founder", False, 600_000_000, SATURDAY - timedelta(days=5)
    )
    news = [(NewsItem("TEST", "Test Corp plunges", "", SATURDAY), "alpaca")]
    result = compute_outlook(
        inputs(daily=daily(trend(11, 0.01)), insiders=[sale], news=news)
    )
    month = horizon(result, "month")
    assert month.direction == "neutral" and month.score == 0
    assert month.summary.startswith("Not enough price history to judge the next month")
    assert all(f.contribution == 0 for f in month.factors)
    assert {f.name for f in month.factors} >= {"Insider trades", "News tone"}


def test_too_little_history_for_any_track_record():
    result = compute_outlook(inputs(daily=daily(trend(11, 0.01))))
    record = horizon(result, "day").track_record
    assert record.samples == 0 and record.hit_rate is None
    assert record.summary == "Too little price history to measure a track record yet."


def test_an_unreliable_signal_is_flagged():
    # Up one day, down the next: every "up yesterday" signal reversed.
    closes = [100.0 if i % 2 == 0 else 102.0 for i in range(300)]  # ends up
    result = compute_outlook(inputs(daily=daily(closes)))
    day = horizon(result, "day")
    assert day.direction == "bullish"
    record = day.track_record
    assert record.hit_rate == 0.0 and record.edge < -0.05
    assert "not been reliable" in record.summary


def test_every_outlook_field_reaches_the_api_schema():
    """The response models must carry every field the engine produces.

    Pydantic silently drops unknown keys, so a field added to a dataclass but
    not to its schema vanishes from the API without any error.
    """
    from dataclasses import fields

    from app.pipeline.outlook import (
        Factor,
        Headline,
        HorizonOutlook,
        TickerOutlook,
        TrackRecord,
        Warning,
    )
    from app.schemas import (
        OutlookWarningResponse,
        HorizonOutlookResponse,
        OutlookFactorResponse,
        OutlookHeadlineResponse,
        TickerOutlookResponse,
        TrackRecordResponse,
    )

    from app.schemas import (
        CompanyProfileResponse,
        FilingResponse,
        MarketSnapshotResponse,
        ScheduledEarningsResponse,
        SymbolMatchResponse,
    )
    from app.services.base import (
        CompanyProfile,
        FilingEvent,
        MarketSnapshot,
        ScheduledEarnings,
        SymbolMatch,
    )

    pairs = [
        (MarketSnapshot, MarketSnapshotResponse),
        (CompanyProfile, CompanyProfileResponse),
        (ScheduledEarnings, ScheduledEarningsResponse),
        (SymbolMatch, SymbolMatchResponse),
        (FilingEvent, FilingResponse),
        (Warning, OutlookWarningResponse),
        (Factor, OutlookFactorResponse),
        (TrackRecord, TrackRecordResponse),
        (HorizonOutlook, HorizonOutlookResponse),
        (Headline, OutlookHeadlineResponse),
        (TickerOutlook, TickerOutlookResponse),
    ]
    for dto, schema in pairs:
        missing = {f.name for f in fields(dto)} - set(schema.model_fields)
        assert not missing, f"{schema.__name__} is missing {missing}"


async def test_track_record_edge_is_sent_by_the_route(api, monkeypatch):
    client, _, _ = api
    headers = await register(client)
    closes = [100.0 if i % 2 == 0 else 102.0 for i in range(300)]

    async def fake_daily(self, ticker, days):
        return daily(closes)

    from app.services.mocks import MockMarketData

    monkeypatch.setattr(MockMarketData, "get_daily_bars", fake_daily)
    body = (await client.get("/outlook/TEST", headers=headers)).json()
    day = next(h for h in body["horizons"] if h["key"] == "day")
    assert day["track_record"]["edge"] < -0.05


# --- reliability, warnings and assessment ------------------------------------


@pytest.mark.parametrize(
    "samples,hit,base,days,expected",
    [
        (200, 0.62, 0.50, 1, "strong"),  # z ~ 3.4
        (100, 0.55, 0.50, 1, "moderate"),  # z = 1.0
        (100, 0.51, 0.50, 1, "weak"),  # no better than a typical day
        (100, 0.40, 0.50, 1, "conflicting"),  # z = -2
        (15, 0.90, 0.50, 1, "insufficient"),  # too few samples
        # 150 overlapping monthly windows are only ~7 independent outcomes.
        (150, 0.70, 0.50, 21, "insufficient"),
        (100, 0.60, 1.0, 1, "insufficient"),  # degenerate base rate
    ],
)
def test_classify_reliability(samples, hit, base, days, expected):
    from app.pipeline.outlook import classify_reliability

    assert classify_reliability(samples, hit, base, days)[0] == expected


def test_overlapping_windows_shrink_the_effective_sample():
    from app.pipeline.outlook import classify_reliability

    _, effective, _ = classify_reliability(110, 0.6, 0.5, 5)
    assert effective == pytest.approx(22.0)


def test_horizon_reports_separate_metrics_and_definitions():
    result = compute_outlook(inputs(daily=daily(wavy_trend(300, 0.003))))
    week = horizon(result, "week")
    assert week.definition == "Next 5 trading sessions"
    assert horizon(result, "month").definition.startswith("Next 21 trading sessions")
    assert week.technical_direction == "bullish"
    assert 0 <= week.signal_strength <= 100
    assert week.reliability in {
        "strong",
        "moderate",
        "weak",
        "conflicting",
        "insufficient",
    }
    assert week.reliability_label
    assert week.assessment_label
    assert len(result.sparkline) == 30
    assert result.relative_volume == pytest.approx(1.0)


def test_conflicting_history_is_a_visible_warning():
    closes = [100.0 if i % 2 == 0 else 102.0 for i in range(300)]  # ends up
    day = horizon(compute_outlook(inputs(daily=daily(closes))), "day")
    assert day.reliability == "conflicting"
    assert day.assessment == "conflicting"
    warning = next(w for w in day.warnings if w.kind == "historical_contradiction")
    assert warning.severity == "warning"
    assert "move the other way" in warning.message


def test_news_against_the_chart_is_flagged():
    news = [
        (
            NewsItem("TEST", f"Test Corp {w}", "", SATURDAY - timedelta(hours=h)),
            "alpaca",
        )
        for h, w in enumerate(["plunges", "faces lawsuit", "warns", "misses"])
    ]
    week = horizon(
        compute_outlook(inputs(daily=daily(wavy_trend(300, 0.003)), news=news)), "week"
    )
    assert week.technical_direction == "bullish"
    assert any(w.kind == "news_conflict" for w in week.warnings)
    assert week.assessment == "conflicting"


def test_overextended_move_is_a_caution():
    closes = [100.0] * 280 + trend(20, 0.02, 100.0)
    week = horizon(compute_outlook(inputs(daily=daily(closes))), "week")
    if week.direction == "bullish":
        assert any(w.kind == "overextended" for w in week.warnings)
    day = horizon(compute_outlook(inputs(daily=daily(closes))), "day")
    assert day.direction == "bullish"
    assert any(
        w.kind == "overextended" and w.severity == "caution" for w in day.warnings
    )


def test_earnings_inside_the_window_is_a_risk_for_longer_horizons_only():
    soon = [ScheduledEarnings("TEST", date(2026, 12, 10), "amc", "Q4")]  # 5 days out
    result = compute_outlook(inputs(daily=daily([100.0] * 300), upcoming=soon))
    kinds = {h.key: {w.kind for w in h.warnings} for h in result.horizons}
    assert "event_risk" not in kinds["day"]
    assert "event_risk" in kinds["week"] and "event_risk" in kinds["month"]


def test_horizons_that_disagree_raise_a_ticker_warning():
    # A long uptrend, then three sharp down days.
    base = trend(297, 0.004)
    closes = base + [base[-1] * (0.97**k) for k in range(1, 4)]
    result = compute_outlook(inputs(daily=daily(closes)))
    leans = {h.key: h.direction for h in result.horizons}
    assert leans["day"] == "bearish" and leans["month"] == "bullish"
    assert any(w.kind == "horizon_disagreement" for w in result.warnings)


def test_thin_history_gives_insufficient_assessment():
    month = horizon(compute_outlook(inputs(daily=daily(trend(11, 0.01)))), "month")
    assert month.assessment == "insufficient"
    assert any(w.kind == "insufficient_data" for w in month.warnings)


def test_bearish_reliability_counts_falls_not_rises():
    closes = wavy_trend(300, -0.003)
    result = compute_outlook(inputs(daily=daily(closes)))
    record = horizon(result, "week").track_record
    assert record.direction == "bearish"
    s = _Series.of(daily(closes))
    falls = sum(s.close[i + 5] < s.close[i] for i in range(20, len(closes) - 5)) / (
        len(closes) - 25
    )
    assert record.base_rate == pytest.approx(falls, abs=1e-3)


# --- cache ------------------------------------------------------------------


async def test_cached_outlook_computes_once_for_concurrent_callers(monkeypatch):
    import asyncio

    from app.pipeline import outlook as module

    calls = []
    real = module.build_outlook

    async def counting(*args, **kwargs):
        calls.append(args[0])
        await asyncio.sleep(0)
        return await real(*args, **kwargs)

    monkeypatch.setattr(module, "build_outlook", counting)
    services = build_services(Settings(_env_file=None))
    results = await asyncio.gather(
        *(module.cached_outlook("AAPL", services) for _ in range(5))
    )
    assert calls == ["AAPL"]
    assert all(r is results[0] for r in results)
    await module.cached_outlook("AAPL", services, light=True)
    assert calls == ["AAPL", "AAPL"]  # light and full are cached separately


async def test_cached_outlook_expires_and_never_caches_failures(monkeypatch):
    from app.pipeline import outlook as module

    attempts = []

    async def flaky(ticker, services, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("boom")
        return "ok"

    monkeypatch.setattr(module, "build_outlook", flaky)
    services = build_services(Settings(_env_file=None))
    with pytest.raises(RuntimeError):
        await module.cached_outlook("MU", services)
    assert await module.cached_outlook("MU", services) == "ok"
    assert await module.cached_outlook("MU", services) == "ok"
    assert len(attempts) == 2
    monkeypatch.setattr(module, "OUTLOOK_CACHE_SECONDS", -1.0)
    module.clear_outlook_cache()
    await module.cached_outlook("MU", services)
    await module.cached_outlook("MU", services)
    assert len(attempts) == 4
