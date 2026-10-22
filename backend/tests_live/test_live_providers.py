"""Live provider smoke tests.

These assert SHAPE, never values: a market moves, filings arrive on their own
schedule, and an assertion on a price would fail for reasons unrelated to our
code. Credentials come from `backend/.env`; nothing is hardcoded here.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.http import aclose_all
from app.services.market_calendar import session_open_utc
from app.services.real import AlpacaMarketData, FinnhubFundamentals, SecEdgarFilings

pytestmark = pytest.mark.live


@pytest.fixture(autouse=True)
async def close_clients():
    yield
    await aclose_all()


async def test_alpaca_returns_a_usable_one_minute_series(alpaca_credentials):
    client = AlpacaMarketData(
        alpaca_credentials.alpaca_api_key, alpaca_credentials.alpaca_api_secret
    )
    client.configure(
        feed=alpaca_credentials.alpaca_feed,
        delay_minutes=alpaca_credentials.alpaca_data_delay_minutes,
        cache_ttl=0.0,
    )
    bars = await client.get_bars("AAPL", 200)
    assert bars, "no bars returned; check entitlement or market holiday"
    stamps = [b.ts for b in bars]
    assert stamps == sorted(stamps)
    assert all(b.ts.tzinfo is not None for b in bars)
    assert all(b.high >= b.low for b in bars)
    # The contract that makes the opening-range rule meaningful.
    session = [b for b in bars if b.ts.date() == bars[-1].ts.date()]
    assert session[0].ts == session_open_utc(bars[-1].ts)


async def test_alpaca_news_parses(alpaca_credentials):
    client = AlpacaMarketData(
        alpaca_credentials.alpaca_api_key, alpaca_credentials.alpaca_api_secret
    )
    client.configure(
        feed=alpaca_credentials.alpaca_feed, delay_minutes=16, cache_ttl=0.0
    )
    items = await client.get_news(
        "AAPL", datetime.now(timezone.utc) - timedelta(days=3)
    )
    for item in items:
        assert item.ticker == "AAPL"
        assert item.published_at.tzinfo is not None
        assert "<" not in item.body


async def test_sec_form4_parses_for_an_active_filer(sec_identity):
    client = SecEdgarFilings(sec_identity.sec_edgar_user_agent)
    rows = await client.get_form4(
        "AAPL", datetime.now(timezone.utc) - timedelta(days=45)
    )
    # May legitimately be empty; what matters is that nothing raised and that
    # anything returned is a real open-market purchase or sale.
    for row in rows:
        assert row.value_usd > 0
        assert row.accession_no
        assert row.filed_at.tzinfo is not None


async def test_sec_8k_parses_for_an_active_filer(sec_identity):
    client = SecEdgarFilings(sec_identity.sec_edgar_user_agent)
    events = await client.get_8k(
        "TSLA", datetime.now(timezone.utc) - timedelta(days=45)
    )
    for event in events:
        assert event.form == "8-K"
        assert event.accession_no
        assert event.summary.startswith("8-K")


async def test_finnhub_earnings_either_returns_rows_or_degrades(finnhub_credentials):
    client = FinnhubFundamentals(finnhub_credentials.finnhub_api_key)
    client.configure(cache_ttl=0.0)
    rows = await client.get_earnings_surprises(
        "AAPL", datetime.now(timezone.utc) - timedelta(days=3)
    )
    for row in rows:
        assert row.eps_estimate is not None
        assert row.reported_at.tzinfo is not None
        assert isinstance(row.surprise_pct, float)
