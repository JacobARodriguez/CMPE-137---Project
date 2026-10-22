"""Real provider clients, driven entirely by recorded responses.

Every request goes through `httpx.MockTransport`, which opens no socket, so
these stay inside the autouse fixture that bans network access.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.domain import Bar, CatalystSource, CatalystType
from app.pipeline.indicators import opening_range
from app.services import http as http_module
from app.services import status as provider_status
from app.services.base import ProviderError, ProviderPremiumError
from app.services.http import (
    RateLimiter,
    TtlCache,
    get_provider_http,
    install_test_transport,
    reset_http_clients,
)
from app.services.market_calendar import (
    et_utc_offset_hours,
    rth_close_utc,
    session_open_utc,
)
from app.services.mocks import MockMaterialityScorer
from app.services.real import (
    AlpacaMarketData,
    FinnhubFundamentals,
    SecEdgarFilings,
    _select_series,
)

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 10, 22, 18, 0, tzinfo=timezone.utc)


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def fast_http(monkeypatch):
    """No pooled state between tests, and retries that cost no wall time."""
    monkeypatch.setattr(http_module, "RETRY_BASE_SECONDS", 0.0)
    provider_status.clear_all()
    reset_http_clients()
    yield
    provider_status.clear_all()
    reset_http_clients()


def alpaca_bars_payload(
    *, sessions: int = 2, premarket_minutes: int = 60, session_minutes: int = 120
) -> dict:
    """Bars across several days, each starting before the 09:30 ET open."""
    rows = []
    for day in range(sessions):
        date = NOW - timedelta(days=sessions - 1 - day)
        open_utc = session_open_utc(date)
        start = open_utc - timedelta(minutes=premarket_minutes)
        for minute in range(premarket_minutes + session_minutes):
            ts = start + timedelta(minutes=minute)
            price = 100.0 + minute * 0.01
            rows.append(
                {
                    "t": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "o": price,
                    "h": price + 0.5,
                    "l": price - 0.5,
                    "c": price + 0.1,
                    "v": 1000 + minute,
                }
            )
    return {"bars": rows, "next_page_token": None}


# --- HTTP layer -------------------------------------------------------------


async def test_ttl_cache_serves_within_ttl_and_expires_after_it(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(http_module.time, "monotonic", lambda: clock["now"])
    cache = TtlCache()
    cache.set("k", "value", ttl=60)
    assert cache.get("k") == (True, "value")
    clock["now"] += 61
    assert cache.get("k") == (False, None)


async def test_concurrent_cache_misses_make_a_single_request():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    install_test_transport("probe", handler)
    client = get_provider_http("probe")
    results = await asyncio.gather(
        *(client.get_json("https://example.invalid/x", ttl=60) for _ in range(5))
    )
    assert results == [{"ok": True}] * 5
    # Single-flight: the runner gathers every ticker at once, so one expiry
    # must not become one request per ticker.
    assert len(calls) == 1


async def test_a_429_is_retried_and_then_succeeds():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="slow down")
        return httpx.Response(200, json={"ok": True})

    install_test_transport("probe", handler)
    assert await get_provider_http("probe").get_json("https://example.invalid/x") == {
        "ok": True
    }
    assert len(attempts) == 2


async def test_a_404_is_not_retried():
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(404, text="nope")

    install_test_transport("probe", handler)
    with pytest.raises(ProviderError):
        await get_provider_http("probe").get_json("https://example.invalid/x")
    assert len(attempts) == 1


async def test_a_403_raises_premium_error():
    install_test_transport("probe", lambda r: httpx.Response(403, text="not entitled"))
    with pytest.raises(ProviderPremiumError):
        await get_provider_http("probe").get_json("https://example.invalid/x")


async def test_rate_limiter_spaces_requests_by_the_configured_interval(monkeypatch):
    clock = {"now": 0.0}
    slept: list[float] = []
    monkeypatch.setattr(http_module.time, "monotonic", lambda: clock["now"])

    async def fake_sleep(delay):
        slept.append(delay)
        clock["now"] += delay

    monkeypatch.setattr(http_module.asyncio, "sleep", fake_sleep)
    limiter = RateLimiter(rate_per_sec=8.0)
    for _ in range(3):
        await limiter.acquire()
    assert slept and all(abs(d - 0.125) < 1e-9 for d in slept)


async def test_clients_are_shared_across_calls():
    install_test_transport("probe", lambda r: httpx.Response(200, json={}))
    assert get_provider_http("probe") is get_provider_http("probe")


# --- market calendar --------------------------------------------------------


def test_eastern_offset_follows_the_us_dst_rule():
    assert et_utc_offset_hours(datetime(2026, 7, 1, tzinfo=timezone.utc)) == 4
    assert et_utc_offset_hours(datetime(2026, 1, 15, tzinfo=timezone.utc)) == 5
    # 2026 transitions: 8 March and 1 November.
    assert et_utc_offset_hours(datetime(2026, 3, 8, 6, tzinfo=timezone.utc)) == 5
    assert et_utc_offset_hours(datetime(2026, 3, 8, 8, tzinfo=timezone.utc)) == 4
    assert et_utc_offset_hours(datetime(2026, 11, 1, 7, tzinfo=timezone.utc)) == 5


def test_session_open_is_1330z_in_summer_and_1430z_in_winter():
    assert session_open_utc(datetime(2026, 7, 1, 18, tzinfo=timezone.utc)) == datetime(
        2026, 7, 1, 13, 30, tzinfo=timezone.utc
    )
    assert session_open_utc(datetime(2026, 1, 15, 18, tzinfo=timezone.utc)) == datetime(
        2026, 1, 15, 14, 30, tzinfo=timezone.utc
    )
    assert rth_close_utc(datetime(2026, 7, 1, 18, tzinfo=timezone.utc)).hour == 20


# --- Alpaca -----------------------------------------------------------------


def alpaca(monkeypatch=None) -> AlpacaMarketData:
    client = AlpacaMarketData("key", "secret")
    client.configure(feed="iex", delay_minutes=16, cache_ttl=0.0)
    return client


async def test_bars_start_at_the_real_session_open_not_the_premarket():
    install_test_transport(
        "alpaca", lambda r: httpx.Response(200, json=alpaca_bars_payload())
    )
    bars = await alpaca().get_bars("AAPL", 200)
    assert bars
    session = [b for b in bars if b.ts.date() == bars[-1].ts.date()]
    # The fixture puts an hour of pre-market in front of every session; the
    # opening range must measure 09:30 ET, not 08:30.
    assert session[0].ts == session_open_utc(bars[-1].ts)


async def test_opening_range_reflects_the_regular_session_only():
    payload = alpaca_bars_payload(premarket_minutes=60, session_minutes=120)
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=payload))
    bars = await alpaca().get_bars("AAPL", 200)
    low_of_premarket = min(
        row["l"]
        for row in payload["bars"]
        if datetime.strptime(row["t"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
        < session_open_utc(bars[-1].ts)
        and datetime.strptime(row["t"], "%Y-%m-%dT%H:%M:%SZ")
        .replace(tzinfo=timezone.utc)
        .date()
        == bars[-1].ts.date()
    )
    rng = opening_range(bars, 15)
    assert rng is not None
    assert rng[1] > low_of_premarket


async def test_bars_keep_warmup_history_from_the_previous_session():
    install_test_transport(
        "alpaca",
        lambda r: httpx.Response(
            200, json=alpaca_bars_payload(sessions=2, session_minutes=20)
        ),
    )
    bars = await alpaca().get_bars("AAPL", 200)
    final = [b for b in bars if b.ts.date() == bars[-1].ts.date()]
    # A short session still has to carry enough history for a 21-period EMA.
    assert len(bars) - len(final) >= 30


async def test_bars_are_ascending_tz_aware_and_deduplicated():
    payload = alpaca_bars_payload(sessions=1)
    payload["bars"].append(dict(payload["bars"][-1]))  # duplicate timestamp
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=payload))
    bars = await alpaca().get_bars("AAPL", 200)
    stamps = [b.ts for b in bars]
    assert stamps == sorted(stamps)
    assert len(stamps) == len(set(stamps))
    assert all(b.ts.tzinfo is timezone.utc for b in bars)


async def test_bars_return_empty_instead_of_raising_when_the_provider_fails():
    install_test_transport("alpaca", lambda r: httpx.Response(500, text="boom"))
    # The runner gathers get_bars without return_exceptions, and the backtest
    # route awaits it directly; raising here costs a whole ticker or a 500.
    assert await alpaca().get_bars("AAPL", 200) == []


async def test_bars_return_empty_when_the_provider_has_no_data():
    install_test_transport("alpaca", lambda r: httpx.Response(200, json={"bars": None}))
    assert await alpaca().get_bars("AAPL", 200) == []


async def test_news_strips_html_and_attributes_the_requested_ticker():
    payload = {
        "news": [
            {
                "headline": "Apple beats",
                "content": "<p>Strong <b>quarter</b></p>",
                "summary": "ignored",
                "created_at": "2026-10-22T13:00:00Z",
                "updated_at": "2026-10-22T19:00:00Z",
                "url": "https://example.invalid/a",
                "symbols": ["MSFT", "AAPL"],
            }
        ]
    }
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=payload))
    items = await alpaca().get_news("AAPL", NOW - timedelta(days=1))
    assert len(items) == 1
    assert items[0].body == "Strong quarter"
    # A multi-symbol wire story must land on the ticker we asked about.
    assert items[0].ticker == "AAPL"
    # created_at, not updated_at: the news key includes it, so a wire
    # correction would otherwise re-fire the same story.
    assert items[0].published_at == datetime(2026, 10, 22, 13, 0, tzinfo=timezone.utc)


def test_select_series_returns_empty_for_no_bars():
    assert _select_series([], 200) == []


# --- SEC EDGAR --------------------------------------------------------------


def sec_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("company_tickers.json"):
        return httpx.Response(200, json=json.loads(fixture("sec_company_tickers.json")))
    if "submissions" in path:
        return httpx.Response(
            200, json=json.loads(fixture("sec_submissions_aapl.json"))
        )
    if path.endswith("form4_purchase.xml"):
        return httpx.Response(200, text=fixture("sec_form4_purchase.xml"))
    if path.endswith("form4_award.xml"):
        return httpx.Response(200, text=fixture("sec_form4_award.xml"))
    if path.endswith("form4_sale.xml"):
        return httpx.Response(200, text=fixture("sec_form4_sale.xml"))
    return httpx.Response(404, text="not found")


def sec() -> SecEdgarFilings:
    client = SecEdgarFilings("Confluence/test (dev@example.invalid)")
    client.configure(submissions_ttl=0.0)
    return client


async def test_form4_sums_shares_times_price_for_an_open_market_purchase():
    install_test_transport("sec_edgar", sec_handler)
    rows = await sec().get_form4("AAPL", NOW - timedelta(days=30))
    purchases = [r for r in rows if r.is_purchase]
    assert len(purchases) == 1
    assert purchases[0].value_usd == pytest.approx(1000 * 250.50)
    assert purchases[0].insider_name == "Buyer Beatrice"


async def test_form4_drops_option_exercises_and_tax_withholding():
    install_test_transport("sec_edgar", sec_handler)
    rows = await sec().get_form4("AAPL", NOW - timedelta(days=30))
    names = {r.insider_name for r in rows}
    # Real Form 4 traffic is dominated by M/F/A codes. Reporting a scheduled
    # tax withholding as insider selling would misrepresent the filing.
    assert "Grantee Gregory" not in names


async def test_form4_tolerates_a_footnote_in_place_of_a_price():
    install_test_transport("sec_edgar", sec_handler)
    # The award fixture's price is a <footnoteId>; it must be skipped rather
    # than crashing the batch.
    assert await sec().get_form4("AAPL", NOW - timedelta(days=30)) != []


async def test_form4_totals_multiple_sale_legs_and_joins_owner_names():
    install_test_transport("sec_edgar", sec_handler)
    rows = await sec().get_form4("AAPL", NOW - timedelta(days=30))
    sales = [r for r in rows if not r.is_purchase]
    assert len(sales) == 1
    assert sales[0].value_usd == pytest.approx(100 * 300.00 + 51 * 343.08)
    assert sales[0].insider_name == "Seller Sam; Trust Theresa"


async def test_form4_carries_the_accession_number_for_dedup():
    install_test_transport("sec_edgar", sec_handler)
    rows = await sec().get_form4("AAPL", NOW - timedelta(days=30))
    assert all(r.accession_no.startswith("0000000000-26-") for r in rows)


async def test_form4_ignores_filings_older_than_since_and_amendments():
    install_test_transport("sec_edgar", sec_handler)
    rows = await sec().get_form4("AAPL", NOW - timedelta(days=30))
    # The fixture holds a 4/A amendment and a 400-day-old Form 4; neither
    # should appear.
    assert len(rows) == 2


async def test_unknown_ticker_returns_empty_without_raising():
    install_test_transport("sec_edgar", sec_handler)
    assert await sec().get_form4("NOPE", NOW - timedelta(days=30)) == []


async def test_cik_map_is_fetched_once_for_concurrent_tickers():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return sec_handler(request)

    install_test_transport("sec_edgar", handler)
    client = SecEdgarFilings("Confluence/test (dev@example.invalid)")
    await asyncio.gather(
        *(
            client.get_form4(t, NOW - timedelta(days=30))
            for t in ("AAPL", "TSLA", "MSFT")
        )
    )
    assert sum(1 for p in calls if p.endswith("company_tickers.json")) == 1


async def test_8k_summary_names_its_item_codes():
    install_test_transport("sec_edgar", sec_handler)
    events = await sec().get_8k("AAPL", NOW - timedelta(days=30))
    assert len(events) == 1
    assert events[0].items == ("2.02", "9.01")
    assert "Results of Operations" in events[0].summary
    assert events[0].accession_no == "0000000000-26-000005"


async def test_8k_reuses_the_submissions_response():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return sec_handler(request)

    install_test_transport("sec_edgar", handler)
    client = SecEdgarFilings("Confluence/test (dev@example.invalid)")
    await client.get_form4("AAPL", NOW - timedelta(days=30))
    await client.get_8k("AAPL", NOW - timedelta(days=30))
    assert sum(1 for p in calls if "submissions" in p) == 1


async def test_sec_degrades_to_empty_when_edgar_is_down():
    install_test_transport("sec_edgar", lambda r: httpx.Response(503, text="down"))
    assert await sec().get_form4("AAPL", NOW - timedelta(days=30)) == []
    assert await sec().get_8k("AAPL", NOW - timedelta(days=30)) == []


# --- Finnhub ----------------------------------------------------------------


def finnhub() -> FinnhubFundamentals:
    client = FinnhubFundamentals("token")
    client.configure(cache_ttl=0.0)
    return client


def finnhub_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, json=json.loads(fixture("finnhub_earnings_calendar.json"))
    )


async def test_earnings_maps_a_reported_quarter_to_a_surprise():
    install_test_transport("finnhub", finnhub_handler)
    rows = await finnhub().get_earnings_surprises("AAPL", NOW - timedelta(days=5))
    assert len(rows) == 1
    assert rows[0].period == "2026Q3"
    assert rows[0].surprise_pct == pytest.approx((1.65 - 1.50) / 1.50 * 100)


async def test_earnings_skips_rows_with_a_null_actual_or_estimate():
    install_test_transport("finnhub", finnhub_handler)
    rows = await finnhub().get_earnings_surprises("AAPL", NOW - timedelta(days=5))
    # A null estimate would make surprise_pct raise TypeError inside the
    # catalyst mapper, which used to cost the ticker its whole cycle.
    assert [r.period for r in rows] == ["2026Q3"]


async def test_earnings_filters_the_shared_window_to_the_requested_ticker():
    install_test_transport("finnhub", finnhub_handler)
    # One unfiltered response serves every watched ticker; the client narrows.
    assert await finnhub().get_earnings_surprises("MSFT", NOW - timedelta(days=5))
    assert await finnhub().get_earnings_surprises("NVDA", NOW - timedelta(days=5)) == []


async def test_earnings_derives_report_time_from_the_session_half():
    install_test_transport("finnhub", finnhub_handler)
    rows = await finnhub().get_earnings_surprises("AAPL", NOW - timedelta(days=5))
    # "amc" => just after the 16:00 ET close.
    assert rows[0].reported_at.hour == 20 and rows[0].reported_at.minute == 5


async def test_earnings_degrades_and_records_a_note_when_not_entitled():
    install_test_transport("finnhub", lambda r: httpx.Response(403, text="no access"))
    client = finnhub()
    assert await client.get_earnings_surprises("AAPL", NOW - timedelta(days=5)) == []
    # /health must say "selected but refusing", not just "finnhub".
    assert "degraded" in provider_status.notes().get("fundamentals", "")


async def test_earnings_stops_reprobing_a_gated_endpoint():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(403, text="no access")

    install_test_transport("finnhub", handler)
    client = finnhub()
    await client.get_earnings_surprises("AAPL", NOW - timedelta(days=5))
    await client.get_earnings_surprises("AAPL", NOW - timedelta(days=5))
    assert len(calls) == 1


# --- catalyst wiring --------------------------------------------------------


async def test_8k_catalyst_is_attributed_to_sec_edgar():
    from app.pipeline.catalysts import catalyst_from_filing
    from app.services.base import FilingEvent

    event = FilingEvent(
        ticker="AAPL",
        form="8-K",
        items=("2.02",),
        summary="8-K: 2.02 Results of Operations and Financial Condition",
        filed_at=NOW,
        accession_no="0000000000-26-000005",
        url="https://example.invalid/8k",
    )
    catalyst = await catalyst_from_filing(event, MockMaterialityScorer())
    assert catalyst is not None
    # Routing SEC documents through the news path would label them "alpaca".
    assert catalyst.source is CatalystSource.SEC_EDGAR
    assert catalyst.type is CatalystType.FILING_8K
    assert catalyst.payload["accession_no"] == "0000000000-26-000005"


async def test_8k_catalyst_identity_is_stable_across_polls():
    from app.pipeline.catalysts import catalyst_from_filing
    from app.services.base import FilingEvent

    event = FilingEvent(
        ticker="AAPL",
        form="8-K",
        items=("2.02",),
        summary="8-K: 2.02 Results of Operations and Financial Condition",
        filed_at=NOW,
        accession_no="0000000000-26-000005",
    )
    first = await catalyst_from_filing(event, MockMaterialityScorer())
    second = await catalyst_from_filing(event, MockMaterialityScorer())
    assert first.id == second.id and len(first.id) == 64


def test_mock_mode_is_preserved_with_no_credentials():
    from app.services.registry import build_services

    services = build_services(Settings(_env_file=None))
    assert set(services.selection.values()) <= {"mock", "paper_mock"}


def test_real_providers_are_selected_when_credentials_are_present():
    from app.services.registry import build_services

    services = build_services(
        Settings(
            _env_file=None,
            alpaca_api_key="k",
            alpaca_api_secret="s",
            finnhub_api_key="f",
            enable_real_filings=True,
        )
    )
    assert services.selection["market_data"] == "alpaca"
    assert services.selection["fundamentals"] == "finnhub"
    assert services.selection["filings"] == "sec_edgar"
    # Out of scope this milestone, and its credential is unset.
    assert services.selection["options_flow"] == "mock"


def test_bars_fixture_helper_builds_tz_aware_rows():
    payload = alpaca_bars_payload(sessions=1)
    assert payload["bars"]
    assert payload["bars"][0]["t"].endswith("Z")


def test_bar_dataclass_accepts_normalised_values():
    bar = Bar(ts=NOW, open=1.0, high=2.0, low=0.5, close=1.5, volume=10.0)
    assert bar.ts.tzinfo is timezone.utc
