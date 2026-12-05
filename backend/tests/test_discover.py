"""Discover: universe parsing, background scan caching, rows, and the route."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from app.config import Settings, get_settings
from app.main import app
from app.pipeline import discover as module
from app.pipeline.discover import DEFAULT_UNIVERSE, parse_universe, scan_state
from app.services.registry import build_services


def test_universe_setting():
    assert parse_universe("") == DEFAULT_UNIVERSE
    assert parse_universe(" aapl, MSFT ,aapl,BAD$ ,brk.b") == ("AAPL", "MSFT", "BRK.B")
    assert parse_universe("$$$,") == DEFAULT_UNIVERSE  # nothing valid: fall back
    assert len(DEFAULT_UNIVERSE) == len(set(DEFAULT_UNIVERSE)) == 45


async def test_scan_runs_in_the_background_once_per_refresh(monkeypatch):
    calls = []
    real = module.cached_outlook

    async def counting(ticker, services, **kwargs):
        calls.append((ticker, kwargs.get("light")))
        return await real(ticker, services, **kwargs)

    monkeypatch.setattr(module, "cached_outlook", counting)
    services = build_services(Settings(_env_file=None))
    universe = ("AAPL", "MSFT", "NVDA")

    first = scan_state(services, universe, timedelta(minutes=30))
    assert first.scanning and first.rows == []  # the request did not wait
    await first.task
    assert not first.scanning and first.scanned_at is not None
    assert [r.ticker for r in first.rows] == list(universe)
    assert all(light for _, light in calls)  # quick scan, rate-limit friendly

    again = scan_state(services, universe, timedelta(minutes=30))
    assert again is first and not again.scanning
    assert len(calls) == 3  # within the refresh window: no new scan

    stale = scan_state(services, universe, timedelta(seconds=0))
    assert stale.scanning
    await stale.task
    assert len(calls) == 6


async def test_one_failing_ticker_does_not_stop_the_scan(monkeypatch):
    real = module.cached_outlook

    async def flaky(ticker, services, **kwargs):
        if ticker == "MSFT":
            raise RuntimeError("provider down")
        return await real(ticker, services, **kwargs)

    monkeypatch.setattr(module, "cached_outlook", flaky)
    services = build_services(Settings(_env_file=None))
    state = scan_state(services, ("AAPL", "MSFT"), timedelta(minutes=30))
    await state.task
    assert [r.ticker for r in state.rows] == ["AAPL"]
    assert state.failed == ["MSFT"]


async def test_rows_carry_names_horizons_and_news_counts():
    services = build_services(Settings(_env_file=None))
    state = scan_state(services, ("MU",), timedelta(minutes=30))
    await state.task
    row = state.rows[0]
    assert row.name == "Micron Technology, Inc."  # from the symbol list
    assert [h.key for h in row.horizons] == ["day", "week", "month"]
    assert row.price is not None and row.news_count >= 0


async def test_discover_route_reports_universe_and_scan_time(api):
    client, _, mock_settings = api
    assert (await client.get("/discover")).status_code == 401
    token = (
        await client.post(
            "/auth/register", json={"email": "x@example.com", "password": "password123"}
        )
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    app.dependency_overrides[get_settings] = lambda: mock_settings.model_copy(
        update={"discover_universe": "AAPL,TSLA"}
    )
    first = (await client.get("/discover", headers=headers)).json()
    assert first["universe"] == ["AAPL", "TSLA"]
    assert first["universe_label"] == "2 stocks configured for scanning"
    assert "not the whole market" in first["note"]
    for _ in range(50):
        body = (await client.get("/discover", headers=headers)).json()
        if not body["scanning"]:
            break
        await asyncio.sleep(0.05)
    else:
        pytest.fail("scan did not finish")
    assert body["scanned_at"] is not None
    assert {r["ticker"] for r in body["rows"]} == {"AAPL", "TSLA"}
