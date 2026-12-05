"""Snapshot, company news/profile, scheduled earnings, 10-K/10-Q, /market routes.

Provider traffic goes through `httpx.MockTransport` (no socket), so these run
inside the autouse fixture that bans network access.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from app.config import Settings, get_settings
from app.main import app
from app.services import http as http_module
from app.services import status as provider_status
from app.services.base import normalize_ticker
from app.services.http import MAX_ATTEMPTS, install_test_transport, reset_http_clients
from app.services.real import AlpacaMarketData, FinnhubFundamentals, SecEdgarFilings
from app.services.registry import build_services

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 10, 22, 18, 0, tzinfo=timezone.utc)
SECRET = "SUPER-SECRET-KEY-123"


def fixture_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def fast_http(monkeypatch):
    monkeypatch.setattr(http_module, "RETRY_BASE_SECONDS", 0.0)
    provider_status.clear_all()
    reset_http_clients()
    yield
    provider_status.clear_all()
    reset_http_clients()


def recorder(response_for):
    """Handler that records every request and answers via `response_for`."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return response_for(request)

    return calls, handler


def alpaca(feed: str = "iex", key: str = "key", secret: str = "secret"):
    client = AlpacaMarketData(key, secret)
    client.configure(feed="iex", delay_minutes=16, cache_ttl=0.0, snapshot_feed=feed)
    return client


def finnhub(token: str = "token") -> FinnhubFundamentals:
    client = FinnhubFundamentals(token)
    client.configure(cache_ttl=0.0)
    return client


def sec() -> SecEdgarFilings:
    client = SecEdgarFilings("Confluence/test (dev@example.invalid)")
    client.configure(submissions_ttl=0.0)
    return client


SNAPSHOT = {
    "symbol": "AAPL",
    "latestTrade": {"t": "2026-10-22T17:59:58.123Z", "p": 231.5, "s": 100},
    "latestQuote": {"t": "2026-10-22T17:59:59Z", "bp": 231.45, "ap": 231.55},
    "minuteBar": {
        "t": "2026-10-22T17:59:00Z",
        "o": 231,
        "h": 232,
        "l": 230,
        "c": 231.5,
    },
    "dailyBar": {"t": "2026-10-22T04:00:00Z", "o": 229, "h": 233, "l": 228, "v": 1.2e6},
    "prevDailyBar": {"t": "2026-10-21T04:00:00Z", "c": 228.4},
}


# --- ticker validation ------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("aapl", "AAPL"),
        (" msft ", "MSFT"),
        ("BRK.B", "BRK.B"),
        ("BF-B", "BF-B"),
        ("", None),
        ("../v2/account", None),
        ("AAPL?feed=sip", None),
        ("TOOLONGTICKER", None),
        ("1ABC", None),
    ],
)
def test_normalize_ticker(raw, expected):
    assert normalize_ticker(raw) == expected


async def test_invalid_tickers_never_reach_any_provider():
    calls, handler = recorder(lambda r: httpx.Response(200, json={}))
    for name in ("alpaca", "finnhub", "sec_edgar"):
        install_test_transport(name, handler)
    bad = "../v2/account"
    since = NOW - timedelta(days=5)
    assert await alpaca().get_snapshot(bad) is None
    assert await alpaca().get_bars(bad, 50) == []
    assert await alpaca().get_news(bad, since) == []
    assert await finnhub().get_company_news(bad, since) == []
    assert await finnhub().get_company_profile(bad) is None
    assert await finnhub().get_upcoming_earnings(bad, 30) == []
    assert await sec().get_filings(bad, since, ("10-K",)) == []
    assert calls == []


# --- Alpaca snapshot --------------------------------------------------------


async def test_snapshot_parses_and_labels_iex_as_realtime_single_venue():
    calls, handler = recorder(lambda r: httpx.Response(200, json=SNAPSHOT))
    install_test_transport("alpaca", handler)
    snap = await alpaca("iex", key="K1", secret="S1").get_snapshot("aapl")
    assert snap.ticker == "AAPL"
    assert snap.price == 231.5 and snap.bid == 231.45 and snap.ask == 231.55
    assert snap.day_high == 233 and snap.prev_close == 228.4
    assert snap.as_of.tzinfo is not None
    assert snap.realtime is True and snap.delay_minutes == 0
    assert "IEX" in snap.coverage
    request = calls[0]
    assert request.url.path == "/v2/stocks/AAPL/snapshot"
    assert request.url.params["feed"] == "iex"
    assert request.headers["APCA-API-KEY-ID"] == "K1"
    assert request.headers["APCA-API-SECRET-KEY"] == "S1"


async def test_snapshot_labels_delayed_sip_as_delayed():
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=SNAPSHOT))
    snap = await alpaca("delayed_sip").get_snapshot("AAPL")
    assert snap.realtime is False and snap.delay_minutes == 15


@pytest.mark.parametrize(
    "payload",
    [{}, {"latestTrade": None}, [], "nonsense", {"latestTrade": {"p": "abc"}}],
)
async def test_snapshot_tolerates_empty_or_malformed_payloads(payload):
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=payload))
    snap = await alpaca().get_snapshot("AAPL")
    # Either nothing usable (None) or a snapshot with the bad field nulled.
    assert snap is None or snap.price is None


async def test_snapshot_returns_none_for_an_unknown_symbol(caplog):
    install_test_transport(
        "alpaca",
        lambda r: httpx.Response(422, json={"message": "invalid symbol: ZZZZ"}),
    )
    assert await alpaca().get_snapshot("ZZZZ") is None
    # An unknown symbol is an expected answer, not an operator-facing error.
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_snapshot_returns_none_on_non_json_body():
    install_test_transport("alpaca", lambda r: httpx.Response(200, text="<html>"))
    assert await alpaca().get_snapshot("AAPL") is None


async def test_registry_passes_the_snapshot_feed_through():
    services = build_services(
        Settings(
            _env_file=None,
            alpaca_api_key="k",
            alpaca_api_secret="s",
            alpaca_snapshot_feed="delayed_sip",
        )
    )
    calls, handler = recorder(lambda r: httpx.Response(200, json=SNAPSHOT))
    install_test_transport("alpaca", handler)
    await services.market_data.get_snapshot("AAPL")
    assert calls[0].url.params["feed"] == "delayed_sip"


def test_alpaca_needs_both_key_and_secret():
    only_key = build_services(Settings(_env_file=None, alpaca_api_key="k"))
    assert only_key.selection["market_data"] == "mock"


# --- Finnhub company news / profile / scheduled earnings --------------------


def _news_rows():
    now = int(datetime.now(timezone.utc).timestamp())
    return [
        {
            "datetime": now - 3600,
            "headline": "Apple unveils new chip",
            "summary": "<p>Apple <b>announced</b> a chip.</p>",
            "url": "https://news.example/1",
            "related": "AAPL",
        },
        {
            "datetime": now - 60,
            "headline": "Apple shares climb",
            "summary": "Shares rose.",
            "url": "https://news.example/2",
        },
        {"datetime": now - 10 * 86400, "headline": "Too old", "summary": ""},
        {"datetime": "not-a-number", "headline": "Malformed"},
        {"datetime": now - 30, "headline": "   "},
    ]


async def test_company_news_parses_trims_and_sorts():
    calls, handler = recorder(lambda r: httpx.Response(200, json=_news_rows()))
    install_test_transport("finnhub", handler)
    since = datetime.now(timezone.utc) - timedelta(days=2)
    items = await finnhub("TOKEN-X").get_company_news("aapl", since)
    assert [i.headline for i in items] == [
        "Apple shares climb",
        "Apple unveils new chip",
    ]
    assert items[1].body == "Apple announced a chip."
    assert all(i.ticker == "AAPL" and i.published_at.tzinfo for i in items)
    request = calls[0]
    assert request.url.path == "/api/v1/company-news"
    assert request.url.params["symbol"] == "AAPL"
    # The token travels in a header, never in the URL where logs would see it.
    assert request.headers["X-Finnhub-Token"] == "TOKEN-X"
    assert "TOKEN-X" not in str(request.url)


@pytest.mark.parametrize("payload", [{"error": "x"}, None, "text", []])
async def test_company_news_tolerates_non_list_payloads(payload):
    install_test_transport("finnhub", lambda r: httpx.Response(200, json=payload))
    assert await finnhub().get_company_news("AAPL", NOW - timedelta(days=2)) == []


async def test_company_news_stops_reprobing_when_not_entitled():
    calls, handler = recorder(lambda r: httpx.Response(403, text="premium"))
    install_test_transport("finnhub", handler)
    client = finnhub()
    assert await client.get_company_news("AAPL", NOW - timedelta(days=2)) == []
    assert await client.get_company_news("MSFT", NOW - timedelta(days=2)) == []
    assert len(calls) == 1


async def test_profile_parses_and_unknown_symbol_is_none():
    def respond(request):
        if request.url.params["symbol"] == "AAPL":
            return httpx.Response(
                200,
                json={
                    "name": "Apple Inc",
                    "exchange": "NASDAQ NMS - GLOBAL MARKET",
                    "finnhubIndustry": "Technology",
                    "country": "US",
                    "currency": "USD",
                    "ipo": "1980-12-12",
                    "marketCapitalization": 3500000.5,
                    "shareOutstanding": 15000.1,
                    "weburl": "https://www.apple.com/",
                },
            )
        return httpx.Response(200, json={})

    install_test_transport("finnhub", respond)
    profile = await finnhub().get_company_profile("AAPL")
    assert profile.name == "Apple Inc" and profile.industry == "Technology"
    assert profile.market_cap_millions == pytest.approx(3500000.5)
    assert await finnhub().get_company_profile("ZZZZ") is None


async def test_upcoming_earnings_keeps_only_future_unreported_rows_for_the_symbol():
    today = datetime.now(timezone.utc).date()
    rows = [
        {
            "symbol": "AAPL",
            "date": (today + timedelta(days=9)).isoformat(),
            "hour": "AMC",
            "year": 2026,
            "quarter": 4,
            "epsEstimate": 1.8,
            "revenueEstimate": 1.2e11,
            "epsActual": None,
        },
        {
            "symbol": "AAPL",
            "date": (today + timedelta(days=2)).isoformat(),
            "hour": "bmo",
            "year": 2026,
            "quarter": 3,
            "epsEstimate": None,
            "epsActual": None,
        },
        {"symbol": "AAPL", "date": today.isoformat(), "epsActual": 1.5},
        {
            "symbol": "AAPL",
            "date": (today - timedelta(days=1)).isoformat(),
            "epsActual": None,
        },
        {
            "symbol": "MSFT",
            "date": (today + timedelta(days=3)).isoformat(),
            "epsActual": None,
        },
        {"symbol": "AAPL", "date": "garbage", "epsActual": None},
    ]
    calls, handler = recorder(
        lambda r: httpx.Response(200, json={"earningsCalendar": rows})
    )
    install_test_transport("finnhub", handler)
    events = await finnhub().get_upcoming_earnings("AAPL", 30)
    assert [e.period for e in events] == ["2026Q3", "2026Q4"]
    assert events[1].hour == "amc" and events[1].eps_estimate == 1.8
    assert events[0].eps_estimate is None
    assert isinstance(events[0].report_date, date)
    assert calls[0].url.params["symbol"] == "AAPL"


async def test_finnhub_rate_limit_is_retried_then_succeeds():
    attempts = []

    def respond(request):
        attempts.append(1)
        if len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="slow down")
        return httpx.Response(200, json=_news_rows())

    install_test_transport("finnhub", respond)
    since = datetime.now(timezone.utc) - timedelta(days=2)
    assert await finnhub().get_company_news("AAPL", since)
    assert len(attempts) == 2


async def test_persistent_rate_limit_degrades_to_empty():
    calls, handler = recorder(lambda r: httpx.Response(429, text="slow down"))
    install_test_transport("finnhub", handler)
    assert await finnhub().get_company_profile("AAPL") is None
    assert len(calls) == MAX_ATTEMPTS


# --- network failures and timeouts ------------------------------------------


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("timed out", request=request)


def _refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


@pytest.mark.parametrize("failure", [_timeout, _refused])
async def test_timeouts_and_network_errors_degrade_after_bounded_retries(failure):
    calls, handler = recorder(failure)
    for name in ("alpaca", "finnhub", "sec_edgar"):
        install_test_transport(name, handler)
    since = NOW - timedelta(days=30)
    assert await alpaca().get_snapshot("AAPL") is None
    assert await finnhub().get_company_news("AAPL", since) == []
    assert await finnhub().get_upcoming_earnings("AAPL", 30) == []
    assert await sec().get_filings("AAPL", since, ("10-Q",)) == []
    # Each call retries a bounded number of times, then gives up.
    assert len(calls) == 4 * MAX_ATTEMPTS


# --- secrets stay out of logs and errors ------------------------------------


async def test_credentials_never_appear_in_logs_on_auth_failure(caplog):
    caplog.set_level(logging.DEBUG)
    install_test_transport(
        "alpaca", lambda r: httpx.Response(401, json={"message": "unauthorized"})
    )
    install_test_transport(
        "finnhub", lambda r: httpx.Response(401, json={"error": "Invalid API key"})
    )
    assert await alpaca(key=SECRET, secret=SECRET).get_snapshot("AAPL") is None
    assert await alpaca(key=SECRET, secret=SECRET).get_bars("AAPL", 50) == []
    assert await finnhub(SECRET).get_company_news("AAPL", NOW) == []
    assert await finnhub(SECRET).get_company_profile("AAPL") is None
    assert caplog.records, "expected the failures to be logged"
    for record in caplog.records:
        text = record.getMessage() + (record.exc_text or "")
        assert SECRET not in text


# --- SEC 10-K / 10-Q --------------------------------------------------------


def _submissions_with(forms: list[tuple[str, str, str]]) -> dict:
    """forms: (form, accession, report_date) filed one day apart, newest first."""
    filed = [(NOW - timedelta(days=i + 1)) for i in range(len(forms))]
    return {
        "cik": "320193",
        "filings": {
            "recent": {
                "form": [f[0] for f in forms],
                "accessionNumber": [f[1] for f in forms],
                "reportDate": [f[2] for f in forms],
                "primaryDocument": [f"doc{i}.htm" for i in range(len(forms))],
                "items": ["" for _ in forms],
                "filingDate": [d.date().isoformat() for d in filed],
                "acceptanceDateTime": [
                    d.strftime("%Y-%m-%dT%H:%M:%S.000Z") for d in filed
                ],
            }
        },
    }


def sec_handler_with(submissions: dict):
    calls, handler = recorder(
        lambda r: (
            httpx.Response(200, json=fixture_json("sec_company_tickers.json"))
            if r.url.path.endswith("company_tickers.json")
            else httpx.Response(200, json=submissions)
            if "submissions" in r.url.path
            else httpx.Response(404)
        )
    )
    return calls, handler


async def test_periodic_reports_are_listed_with_period_and_document_url():
    calls, handler = sec_handler_with(
        _submissions_with(
            [
                ("10-Q", "0000320193-26-000010", "2026-09-27"),
                ("8-K", "0000320193-26-000009", ""),
                ("10-K/A", "0000320193-26-000008", "2025-09-27"),
                ("10-K", "0000320193-26-000007", "2025-09-27"),
            ]
        )
    )
    install_test_transport("sec_edgar", handler)
    events = await sec().get_filings("AAPL", NOW - timedelta(days=30), ("10-K", "10-Q"))
    assert [e.form for e in events] == ["10-Q", "10-K"]  # exact match, no 10-K/A
    assert events[0].report_date == "2026-09-27"
    assert events[0].summary == "10-Q quarterly report for the period ending 2026-09-27"
    assert events[0].url.endswith("/320193/000032019326000010/doc0.htm")
    assert all(r.headers["User-Agent"].startswith("Confluence/test") for r in calls)


async def test_amendments_are_returned_when_asked_for():
    _, handler = sec_handler_with(
        _submissions_with([("10-K/A", "0000320193-26-000008", "2025-09-27")])
    )
    install_test_transport("sec_edgar", handler)
    events = await sec().get_filings("AAPL", NOW - timedelta(days=30), ("10-K/A",))
    assert events[0].summary.startswith("10-K annual report (amendment)")


async def test_filings_from_the_shared_fixture_include_the_10q():
    _, handler = sec_handler_with(fixture_json("sec_submissions_aapl.json"))
    install_test_transport("sec_edgar", handler)
    events = await sec().get_filings("AAPL", NOW - timedelta(days=30), ("10-Q",))
    assert [e.accession_no for e in events] == ["0000000000-26-000008"]
    assert events[0].report_date == ""


async def test_filings_accept_a_cik_without_the_ticker_map():
    calls, handler = sec_handler_with(
        _submissions_with([("10-Q", "0000320193-26-000010", "2026-09-27")])
    )
    install_test_transport("sec_edgar", handler)
    events = await sec().get_filings("320193", NOW - timedelta(days=30), ("10-Q",))
    assert len(events) == 1
    assert not any(r.url.path.endswith("company_tickers.json") for r in calls)
    assert calls[0].url.path.endswith("CIK0000320193.json")


async def test_class_share_tickers_match_secs_dash_spelling():
    tickers = {"0": {"cik_str": 1067983, "ticker": "BRK-B", "title": "Berkshire"}}
    submissions = _submissions_with([("10-Q", "0001067983-26-000001", "2026-09-30")])

    def respond(request):
        if request.url.path.endswith("company_tickers.json"):
            return httpx.Response(200, json=tickers)
        return httpx.Response(200, json=submissions)

    install_test_transport("sec_edgar", respond)
    events = await sec().get_filings("BRK.B", NOW - timedelta(days=30), ("10-Q",))
    assert len(events) == 1


async def test_malformed_submissions_degrade_to_empty():
    _, handler = sec_handler_with({"filings": {"recent": {"form": "not-a-list"}}})
    install_test_transport("sec_edgar", handler)
    assert await sec().get_filings("AAPL", NOW - timedelta(days=30), ("10-K",)) == []


async def test_get_8k_still_uses_the_raw_document_not_the_renderer():
    submissions = _submissions_with([("8-K", "0000320193-26-000009", "")])
    submissions["filings"]["recent"]["primaryDocument"] = ["xsl/aapl-8k.htm"]
    submissions["filings"]["recent"]["items"] = ["2.02"]
    _, handler = sec_handler_with(submissions)
    install_test_transport("sec_edgar", handler)
    events = await sec().get_8k("AAPL", NOW - timedelta(days=30))
    assert events[0].url.endswith("/aapl-8k.htm") and "xsl" not in events[0].url
    assert events[0].summary.startswith("8-K")


# --- /market routes ---------------------------------------------------------


async def register(client) -> dict:
    response = await client.post(
        "/auth/register", json={"email": "m@example.com", "password": "password123"}
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_market_routes_require_authentication(api):
    client, _, _ = api
    for path in ("snapshot", "bars", "news", "profile", "earnings", "filings"):
        assert (await client.get(f"/market/AAPL/{path}")).status_code == 401


async def test_market_routes_serve_labelled_mock_data_without_keys(api):
    client, _, _ = api
    headers = await register(client)

    snap = await client.get("/market/aapl/snapshot", headers=headers)
    assert snap.status_code == 200, snap.text
    assert snap.json()["provider"] == "mock" and snap.json()["realtime"] is False
    assert snap.json()["ticker"] == "AAPL"

    bars = (await client.get("/market/AAPL/bars?limit=60", headers=headers)).json()
    assert bars["provider"] == "mock" and len(bars["bars"]) == 60

    profile = (await client.get("/market/AAPL/profile", headers=headers)).json()
    assert profile["provider"] == "mock" and profile["name"]

    earnings = await client.get("/market/AAPL/earnings?days=90", headers=headers)
    assert earnings.status_code == 200
    assert all(e["provider"] == "mock" for e in earnings.json())

    filings = (await client.get("/market/AAPL/filings", headers=headers)).json()
    assert {f["form"] for f in filings} == {"10-Q", "10-K"}

    news = (await client.get("/market/AAPL/news?hours=720", headers=headers)).json()
    assert news and all(n["provider"] == "mock" for n in news)


async def test_market_routes_reject_bad_input(api):
    client, _, _ = api
    headers = await register(client)
    assert (
        await client.get("/market/AA$PL/snapshot", headers=headers)
    ).status_code == 422
    assert (await client.get("/market/1ABC/news", headers=headers)).status_code == 422
    bad_form = await client.get("/market/AAPL/filings?forms=S-1", headers=headers)
    assert bad_form.status_code == 422 and "S-1" in bad_form.json()["detail"]
    assert (
        await client.get("/market/AAPL/bars?limit=0", headers=headers)
    ).status_code == 422
    assert (
        await client.get("/market/320193/filings?forms=10-K", headers=headers)
    ).status_code == 200


async def test_market_routes_run_through_the_real_clients(api):
    """End-to-end: route -> registry -> real client -> shared HTTP layer."""
    client, _, mock_settings = api
    headers = await register(client)
    live_like = Settings(
        _env_file=None,
        database_url=mock_settings.database_url,
        alpaca_api_key="k",
        alpaca_api_secret="s",
        finnhub_api_key="f",
        enable_real_filings=True,
        sec_edgar_user_agent="Confluence/test (dev@example.invalid)",
        submissions_cache_seconds=0,
    )
    app.dependency_overrides[get_settings] = lambda: live_like

    now = int(datetime.now(timezone.utc).timestamp())
    install_test_transport(
        "alpaca",
        lambda r: (
            httpx.Response(200, json=SNAPSHOT)
            if r.url.path.endswith("/snapshot")
            else httpx.Response(
                200,
                json={
                    "news": [
                        {
                            "headline": "Apple shares climb",
                            "created_at": datetime.now(timezone.utc).isoformat(),
                            "content": "dup",
                            "url": "https://a/1",
                        }
                    ]
                },
            )
        ),
    )
    install_test_transport(
        "finnhub",
        lambda r: httpx.Response(
            200,
            json=[
                {
                    "datetime": now - 10,
                    "headline": "Apple  shares climb",
                    "summary": "dup",
                },
                {"datetime": now - 20, "headline": "Only on Finnhub", "summary": "x"},
            ],
        ),
    )
    _, sec_handler = sec_handler_with(
        _submissions_with([("10-K", "0000320193-26-000007", "2026-09-27")])
    )
    install_test_transport("sec_edgar", sec_handler)

    snap = (await client.get("/market/AAPL/snapshot", headers=headers)).json()
    assert snap["provider"] == "alpaca" and snap["feed"] == "iex"
    assert snap["realtime"] is True and snap["price"] == 231.5

    news = (await client.get("/market/AAPL/news", headers=headers)).json()
    # The duplicate story (whitespace aside) is kept once, from the first source.
    assert [(n["headline"], n["provider"]) for n in news] == [
        ("Apple shares climb", "alpaca"),
        ("Only on Finnhub", "finnhub"),
    ]

    filings = (
        await client.get("/market/AAPL/filings?forms=10-K", headers=headers)
    ).json()
    assert filings[0]["provider"] == "sec_edgar"
    assert filings[0]["report_date"] == "2026-09-27"


async def test_market_snapshot_is_404_when_the_provider_has_nothing(api):
    client, _, mock_settings = api
    headers = await register(client)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        database_url=mock_settings.database_url,
        alpaca_api_key="k",
        alpaca_api_secret="s",
    )
    install_test_transport("alpaca", lambda r: httpx.Response(500, text="down"))
    response = await client.get("/market/AAPL/snapshot", headers=headers)
    assert response.status_code == 404
