"""Ticker / company-name autocomplete: ranking, Alpaca asset list, route."""

from __future__ import annotations

import httpx
import pytest

from app.config import Settings, get_settings
from app.main import app
from app.services import http as http_module
from app.services.base import SymbolMatch
from app.services.http import install_test_transport, reset_http_clients
from app.services.real import AlpacaMarketData
from app.services.registry import build_services
from app.services.symbol_search import clean_name, rank_symbols


@pytest.fixture(autouse=True)
def fast_http(monkeypatch):
    monkeypatch.setattr(http_module, "RETRY_BASE_SECONDS", 0.0)
    reset_http_clients()
    yield
    reset_http_clients()


UNIVERSE = [
    SymbolMatch("MU", "Micron Technology, Inc.", "NASDAQ"),
    SymbolMatch("MUFG", "Mitsubishi UFJ Financial Group", "NYSE"),
    SymbolMatch("NVDA", "NVIDIA Corporation", "NASDAQ"),
    SymbolMatch("NOW", "ServiceNow, Inc.", "NYSE"),
    SymbolMatch("N", "Fictional N Corp", "NYSE"),
    SymbolMatch("MCRNX", "Micron Solutions Pink", "OTC"),
    SymbolMatch("MCRN", "Micron Solutions Inc", "NYSE"),
    SymbolMatch("AAPL", "Apple Inc.", "NASDAQ"),
]


def symbols(matches):
    return [m.symbol for m in matches]


# --- ranking ----------------------------------------------------------------


def test_exact_ticker_beats_ticker_prefix():
    assert symbols(rank_symbols(UNIVERSE, "mu", 10))[:2] == ["MU", "MUFG"]


def test_ticker_prefix_lists_shorter_symbols_first():
    assert symbols(rank_symbols(UNIVERSE, "n", 10))[:3] == ["N", "NOW", "NVDA"]


def test_company_name_finds_the_ticker():
    results = symbols(rank_symbols(UNIVERSE, "micron", 10))
    assert results[0] == "MU"
    # Same rank, so the major-venue listing outranks the OTC one.
    assert results.index("MCRN") < results.index("MCRNX")


def test_any_word_of_the_name_matches_case_insensitively():
    assert symbols(rank_symbols(UNIVERSE, "TECHNOLOGY", 10)) == ["MU"]
    assert symbols(rank_symbols(UNIVERSE, "corp", 10)) == ["N", "NVDA"]


def test_class_shares_rank_with_their_base_ticker():
    universe = [
        SymbolMatch("BRKC", "YieldMax BRK.B Option Income", "ARCA"),
        SymbolMatch("BRK.B", "Berkshire Hathaway Class B", "NYSE"),
        SymbolMatch("BRK.A", "Berkshire Hathaway Inc.", "NYSE"),
    ]
    assert symbols(rank_symbols(universe, "brk", 3)) == ["BRK.A", "BRK.B", "BRKC"]


def test_multi_word_phrases_match_at_a_word_boundary():
    universe = [
        SymbolMatch("SPY", "SPDR S&P 500 ETF Trust", "ARCA"),
        SymbolMatch("XSP", "Fund holding XS&P 500 lookalikes", "ARCA"),
    ]
    # Word-boundary match (rank 3) beats a mid-word substring (rank 4).
    assert symbols(rank_symbols(universe, "s&p 500", 5)) == ["SPY", "XSP"]


def test_substring_needs_three_characters():
    assert symbols(rank_symbols(UNIVERSE, "ple", 10)) == ["AAPL"]  # "Apple"
    assert rank_symbols(UNIVERSE, "pl", 10) == []


@pytest.mark.parametrize("query", ["", "   ", None])
def test_blank_query_returns_nothing(query):
    assert rank_symbols(UNIVERSE, query, 10) == []


def test_limit_is_respected():
    assert len(rank_symbols(UNIVERSE, "m", 2)) == 2
    assert rank_symbols(UNIVERSE, "m", 0) == []


def test_clean_name_drops_share_type_noise():
    assert clean_name("Micron Technology, Inc. Common Stock") == (
        "Micron Technology, Inc."
    )
    assert clean_name("Alphabet Inc. Class A Common Stock") == "Alphabet Inc. Class A"
    assert clean_name("SPDR S&P 500 ETF Trust") == "SPDR S&P 500 ETF Trust"


# --- Alpaca asset list ------------------------------------------------------


def asset(symbol, name, exchange="NASDAQ", tradable=True, status="active"):
    return {
        "symbol": symbol,
        "name": name,
        "exchange": exchange,
        "tradable": tradable,
        "status": status,
        "class": "us_equity",
    }


ASSETS = [
    asset("MU", "Micron Technology, Inc. Common Stock"),
    asset("SPY", "SPDR S&P 500 ETF Trust", "ARCA"),
    asset("BRK.B", "Berkshire Hathaway Inc. Class B", "NYSE"),
    asset("DEAD", "Delisted Micron Corp", tradable=False),
    asset("GONE", "Inactive Micron Holdings", status="inactive"),
    asset("BAD$", "Micron Odd Symbol"),  # fails normalize_ticker
    {"symbol": None},  # malformed
    "garbage",
]


def alpaca(trading_url=None) -> AlpacaMarketData:
    client = AlpacaMarketData("KEY", "SECRET")
    client.configure(
        feed="iex", delay_minutes=16, cache_ttl=0.0, trading_url=trading_url
    )
    return client


async def test_search_uses_the_trading_api_asset_list():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json=ASSETS)

    install_test_transport("alpaca", respond)
    results = await alpaca().search_symbols("micron", 10)
    assert [(m.symbol, m.name) for m in results] == [("MU", "Micron Technology, Inc.")]
    request = calls[0]
    assert request.url.host == "paper-api.alpaca.markets"
    assert request.url.path == "/v2/assets"
    assert request.url.params["status"] == "active"
    assert request.url.params["asset_class"] == "us_equity"
    assert request.headers["APCA-API-KEY-ID"] == "KEY"


async def test_search_finds_etfs_and_class_shares():
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=ASSETS))
    client = alpaca()
    assert symbols(await client.search_symbols("spy", 5)) == ["SPY"]
    assert symbols(await client.search_symbols("s&p", 5)) == ["SPY"]
    assert symbols(await client.search_symbols("berkshire", 5)) == ["BRK.B"]


async def test_the_asset_list_is_fetched_once_for_many_keystrokes():
    calls = []

    def respond(request):
        calls.append(1)
        return httpx.Response(200, json=ASSETS)

    install_test_transport("alpaca", respond)
    client = alpaca()
    for prefix in ("m", "mi", "mic", "micr", "micro", "micron"):
        await client.search_symbols(prefix, 10)
    assert len(calls) == 1


async def test_the_full_size_asset_list_is_not_rejected_by_the_size_cap():
    # The real list is ~6.5 MB, over the 2 MB default response cap.
    big = [asset(f"Z{i:05d}"[:6], f"Filler Company {i}") for i in range(30_000)]
    big.append(asset("MU", "Micron Technology, Inc. Common Stock"))
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=big))
    assert symbols(await alpaca().search_symbols("micron", 3)) == ["MU"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"message": "unauthorized"}),
        httpx.Response(503, text="down"),
        httpx.Response(200, json={"not": "a list"}),
        httpx.Response(200, text="<html>"),
    ],
)
async def test_search_degrades_to_empty(response):
    install_test_transport("alpaca", lambda r: response)
    assert await alpaca().search_symbols("micron", 10) == []


async def test_registry_passes_the_trading_url():
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json=ASSETS)

    install_test_transport("alpaca", respond)
    services = build_services(
        Settings(
            _env_file=None,
            alpaca_api_key="k",
            alpaca_api_secret="s",
            alpaca_trading_url="https://api.alpaca.markets/",
        )
    )
    await services.market_data.search_symbols("mu", 5)
    assert str(calls[0].url).startswith("https://api.alpaca.markets/v2/assets")


async def test_mock_search_works_offline():
    services = build_services(Settings(_env_file=None))
    assert symbols(await services.market_data.search_symbols("micron", 5)) == ["MU"]
    assert "SPY" in symbols(await services.market_data.search_symbols("s&p", 5))


# --- route ------------------------------------------------------------------


async def register(client) -> dict:
    response = await client.post(
        "/auth/register", json={"email": "s@example.com", "password": "password123"}
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_search_route_requires_authentication(api):
    client, _, _ = api
    assert (await client.get("/market/search?q=mu")).status_code == 401


async def test_search_route_in_mock_mode(api):
    client, _, _ = api
    headers = await register(client)
    response = await client.get("/market/search?q=micron", headers=headers)
    assert response.status_code == 200
    assert response.json()[0] == {
        "symbol": "MU",
        "name": "Micron Technology, Inc.",
        "exchange": "NASDAQ",
        "provider": "mock",
    }
    empty = await client.get("/market/search?q=", headers=headers)
    assert empty.status_code == 200 and empty.json() == []


async def test_search_route_validates_input(api):
    client, _, _ = api
    headers = await register(client)
    too_long = "x" * 51
    assert (
        await client.get(f"/market/search?q={too_long}", headers=headers)
    ).status_code == 422
    assert (
        await client.get("/market/search?q=mu&limit=26", headers=headers)
    ).status_code == 422
    capped = await client.get("/market/search?q=a&limit=2", headers=headers)
    assert len(capped.json()) <= 2


async def test_search_route_through_the_real_alpaca_client(api):
    client, _, mock_settings = api
    headers = await register(client)
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        database_url=mock_settings.database_url,
        alpaca_api_key="k",
        alpaca_api_secret="s",
    )
    install_test_transport("alpaca", lambda r: httpx.Response(200, json=ASSETS))
    response = await client.get("/market/search?q=micron", headers=headers)
    assert [(m["symbol"], m["provider"]) for m in response.json()] == [("MU", "alpaca")]
