"""Integration tests through the actual FastAPI app, with real JWT/passwords."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.db.models import AlertRow, CatalystRow, OutcomeRow, RuleRow
from app.domain import utcnow
from app.security import create_access_token

pytestmark = pytest.mark.asyncio


async def register(client, email="owner@example.com"):
    response = await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def profile(**changes):
    return {
        "name": " Custom ",
        "combinator": "and",
        "is_active": False,
        "rules": [
            {"type": "orb", "params": {"minutes": 15, "threshold_pct": 0.1}},
            {"type": "ema_cross", "params": {"fast": 9, "slow": 21}, "enabled": False},
            {"type": "volume_spike", "params": {"lookback": 20, "multiple": 2.0}},
            {"type": "vwap_reclaim", "params": {"lookback": 30}},
        ],
        **changes,
    }


async def test_registration_login_and_authentication(api):
    client, _, settings = api
    headers = await register(client)
    me = await client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "owner@example.com"
    duplicate = await client.post(
        "/auth/register", json={"email": "owner@example.com", "password": "password123"}
    )
    assert duplicate.status_code == 409
    login = await client.post(
        "/auth/login", json={"email": "owner@example.com", "password": "password123"}
    )
    assert login.status_code == 200
    assert (
        await client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        )
    ).status_code == 200
    for email, password in [
        ("owner@example.com", "wrong"),
        ("missing@example.com", "password123"),
    ]:
        assert (
            await client.post(
                "/auth/login", json={"email": email, "password": password}
            )
        ).status_code == 401
    for path in ["/auth/me", "/watchlist", "/rule-sets", "/alerts"]:
        response = await client.get(path)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
    expired = create_access_token(me.json()["id"], settings.secret_key, -1)
    for token in ["not-a-jwt", expired]:
        assert (
            await client.get("/rule-sets", headers={"Authorization": f"Bearer {token}"})
        ).status_code == 401


async def test_watchlist_lifecycle_and_isolation(api):
    client, _, _ = api
    owner = await register(client)
    other = await register(client, "other@example.com")
    added = await client.post(
        "/watchlist", headers=owner, json={"ticker": " aapl ", "sector": "Tech"}
    )
    assert added.status_code == 201
    assert added.json()["ticker"] == "AAPL"
    assert (await client.get("/watchlist", headers=owner)).json() == [added.json()]
    assert (
        await client.post("/watchlist", headers=owner, json={"ticker": "AAPL"})
    ).status_code == 409
    assert (await client.get("/watchlist", headers=other)).json() == []
    assert (await client.delete("/watchlist/AAPL", headers=other)).status_code == 404
    assert (await client.delete("/watchlist/aapl", headers=owner)).status_code == 204
    assert (await client.get("/watchlist", headers=owner)).json() == []
    assert (await client.delete("/watchlist/AAPL", headers=owner)).status_code == 404


async def test_rule_creation_activation_ownership_and_deletion(api):
    client, factory, _ = api
    owner = await register(client)
    other = await register(client, "other@example.com")
    defaults = (await client.get("/rule-sets", headers=owner)).json()
    assert len(defaults) == 1 and defaults[0]["is_active"]
    created = await client.post("/rule-sets", headers=owner, json=profile())
    assert created.status_code == 201, created.text
    saved = created.json()
    assert saved["name"] == "Custom"
    assert saved["combinator"] == "and" and not saved["is_active"]
    assert saved["rules"][1]["enabled"] is False
    assert saved["rules"][2]["params"] == {"lookback": 20, "multiple": 2.0}
    path = f"/rule-sets/{saved['id']}"
    assert (await client.post(path + "/activate", headers=other)).status_code == 404
    assert (await client.delete(path, headers=other)).status_code == 404
    assert saved["id"] not in [
        r["id"] for r in (await client.get("/rule-sets", headers=other)).json()
    ]
    for _ in range(2):
        assert (await client.post(path + "/activate", headers=owner)).json()[
            "is_active"
        ]
        rows = (await client.get("/rule-sets", headers=owner)).json()
        assert [r["id"] for r in rows if r["is_active"]] == [saved["id"]]
    assert (await client.delete(path, headers=owner)).status_code == 409
    replacement = await client.post(
        "/rule-sets", headers=owner, json=profile(name="Replacement", is_active=True)
    )
    assert replacement.status_code == 201
    rows = (await client.get("/rule-sets", headers=owner)).json()
    assert [r["id"] for r in rows if r["is_active"]] == [replacement.json()["id"]]
    assert (await client.delete(path, headers=owner)).status_code == 204
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(RuleRow)
                .where(RuleRow.rule_set_id == saved["id"])
            )
            == 0
        )
    assert (await client.get("/rule-sets", headers=other)).json()[0]["is_active"]


async def test_rule_set_update_replaces_rules_and_keeps_activation(api):
    client, factory, _ = api
    owner = await register(client)
    other = await register(client, "other@example.com")
    default = (await client.get("/rule-sets", headers=owner)).json()[0]
    path = f"/rule-sets/{default['id']}"
    edit = {
        "name": " Tight ",
        "combinator": "and",
        "rules": [
            {"type": "orb", "params": {"minutes": 30, "threshold_pct": 0.25}},
            {"type": "volume_spike", "params": {"lookback": 10, "multiple": 3.0}},
        ],
    }
    assert (await client.put(path, headers=other, json=edit)).status_code == 404
    assert (await client.put("/rule-sets/99999", headers=owner, json=edit)).status_code == 404

    updated = await client.put(path, headers=owner, json=edit)
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["id"] == default["id"]
    assert body["name"] == "Tight" and body["combinator"] == "and"
    # Editing never changes which profile is active.
    assert body["is_active"] is True
    assert [r["type"] for r in body["rules"]] == ["orb", "volume_spike"]
    assert body["rules"][0]["params"] == {"minutes": 30, "threshold_pct": 0.25}
    assert (await client.get("/rule-sets", headers=owner)).json() == [body]
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(RuleRow)
                .where(RuleRow.rule_set_id == default["id"])
            )
            == 2
        )

    # An invalid edit is rejected and leaves the saved profile untouched.
    bad = edit | {"rules": [{"type": "ema_cross", "params": {"fast": 21, "slow": 9}}]}
    assert (await client.put(path, headers=owner, json=bad)).status_code == 422
    assert (await client.get("/rule-sets", headers=owner)).json() == [body]


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "   "},
        {"rules": []},
        {"combinator": "xor"},
        {"rules": [{"type": "orb", "enabled": False}]},
        *(
            {"rules": [{"type": kind, "params": params}]}
            for kind, params in [
                ("unknown", {}),
                ("orb", {"minutes": 0}),
                ("orb", {"minutes": 1.5}),
                ("orb", {"minutes": "15"}),
                ("orb", {"minutes": True}),
                ("orb", {"threshold_pct": -0.1}),
                ("orb", {"bogus": 1}),
                ("ema_cross", {"fast": 21, "slow": 21}),
                ("ema_cross", {"fast": 22}),
                ("volume_spike", {"lookback": -1}),
                ("volume_spike", {"multiple": None}),
                ("vwap_reclaim", {"lookback": []}),
            ]
        ),
    ],
)
async def test_invalid_rules_rejected_without_changing_active_profile(api, changes):
    client, _, _ = api
    headers = await register(client)
    before = (await client.get("/rule-sets", headers=headers)).json()
    result = await client.post(
        "/rule-sets", headers=headers, json=profile(is_active=True, **changes)
    )
    assert result.status_code == 422, result.text
    assert (await client.get("/rule-sets", headers=headers)).json() == before


async def test_alert_filters_and_user_isolation(api):
    client, factory, _ = api
    owner = await register(client)
    other = await register(client, "other@example.com")
    owner_id = (await client.get("/auth/me", headers=owner)).json()["id"]
    other_id = (await client.get("/auth/me", headers=other)).json()["id"]
    now = utcnow()
    async with factory() as session:
        for uid, ticker, direction, kind, confidence, status, minutes in [
            (owner_id, "AAPL", "bullish", "news", 0.9, "confirmed", 3),
            (owner_id, "TSLA", "bearish", "options_flow", 0.6, "confirmed", 1),
            (owner_id, "AAPL", "bullish", "news", 0.95, "pending", 0),
            (other_id, "AAPL", "bullish", "news", 1.0, "confirmed", 0),
        ]:
            session.add(
                AlertRow(
                    user_id=uid,
                    ticker=ticker,
                    direction=direction,
                    catalyst_type=kind,
                    confidence=confidence,
                    status=status,
                    why="fixture",
                    created_at=now - timedelta(minutes=minutes),
                    rule_tags=["orb"],
                )
            )
        await session.commit()
    # Alerts are only listed for tickers on the user's watchlist.
    for headers, ticker in [(owner, "AAPL"), (owner, "TSLA"), (other, "AAPL")]:
        added = await client.post(
            "/watchlist", headers=headers, json={"ticker": ticker}
        )
        assert added.status_code == 201

    async def query(**params):
        response = await client.get("/alerts", headers=owner, params=params)
        assert response.status_code == 200
        return response.json()

    assert [r["ticker"] for r in await query()] == ["AAPL", "TSLA"]
    for params in [
        {"tickers": "aapl"},
        {"direction": "bullish"},
        {"catalyst_types": "news"},
        {"min_confidence": 0.8},
    ]:
        assert len(await query(**params)) == 1
    assert len(await query(confirmed_only=False)) == 3
    assert [r["ticker"] for r in await query(sort_by="recency", limit=1)] == ["TSLA"]
    assert await query(tickers="AAPL", direction="bearish") == []


async def test_alerts_follow_the_watchlist(api):
    client, factory, _ = api
    headers = await register(client)
    user_id = (await client.get("/auth/me", headers=headers)).json()["id"]
    async with factory() as session:
        for ticker in ("AAPL", "NVDA"):
            session.add(
                AlertRow(
                    user_id=user_id,
                    ticker=ticker,
                    direction="bullish",
                    catalyst_type="news",
                    confidence=0.7,
                    status="confirmed",
                    why="fixture",
                    rule_tags=["orb"],
                )
            )
        await session.commit()

    async def tickers():
        response = await client.get("/alerts", headers=headers)
        assert response.status_code == 200
        return sorted(r["ticker"] for r in response.json())

    assert await tickers() == []  # nothing watched, nothing shown
    await client.post("/watchlist", headers=headers, json={"ticker": "NVDA"})
    assert await tickers() == ["NVDA"]
    await client.post("/watchlist", headers=headers, json={"ticker": "AAPL"})
    assert await tickers() == ["AAPL", "NVDA"]
    assert (await client.delete("/watchlist/AAPL", headers=headers)).status_code == 204
    assert await tickers() == ["NVDA"]


async def test_backtest_requires_owned_rule_set(api):
    client, _, _ = api
    owner = await register(client)
    other = await register(client, "other@example.com")
    rule_id = (await client.get("/rule-sets", headers=owner)).json()[0]["id"]
    body = {"ticker": " aapl ", "rule_set_id": rule_id, "bars": 100, "horizon_bars": 10}
    result = await client.post("/backtest", headers=owner, json=body)
    assert result.status_code == 200, result.text
    data = result.json()
    # 100 input bars minus 25 warm-up bars and the 10-bar forward horizon.
    assert data["ticker"] == "AAPL" and data["bars_tested"] == 65
    assert data["signal_count"] > 0
    assert data["signal_count"] == len(data["signals"])
    assert all(s["index"] + 10 < 100 for s in data["signals"])
    assert (await client.post("/backtest", headers=other, json=body)).status_code == 404
    assert (
        await client.post(
            "/backtest", headers=owner, json=body | {"rule_set_id": 99999}
        )
    ).status_code == 404


async def test_alert_persistence_deduplicates_after_runner_restart(api):
    from app.pipeline.ranking import build_ranker
    from app.pipeline.runner import PipelineRunner, group_watchers
    from app.pipeline.windows import InMemoryWindowStore
    from app.repository import persist_alert
    from app.services.registry import build_services
    from tests.test_pipeline import DEFAULT_RULES

    client, factory, settings = api
    await register(client)
    counts = []
    for _ in range(2):
        runner = PipelineRunner(
            build_services(settings), InMemoryWindowStore(), build_ranker()
        )
        alerts, _ = await runner.run_cycle(group_watchers([("AAPL", 1, DEFAULT_RULES)]))
        assert alerts
        async with factory() as session:
            saved = [await persist_alert(session, alert) for alert in alerts]
            await session.commit()
            counts.append(sum(row is not None for row in saved))
    assert counts[0] > 0 and counts[1] == 0
    async with factory() as session:
        for model in (AlertRow, OutcomeRow, CatalystRow):
            assert (
                await session.scalar(select(func.count()).select_from(model))
                == counts[0]
            )


async def test_backtest_returns_503_when_market_data_is_unavailable(api, monkeypatch):
    """A dead provider is an upstream failure, not an internal server error."""
    from dataclasses import replace as _replace

    from app.services.registry import build_services as _build

    client, _, settings = api
    headers = await register(client)
    rule_id = (await client.get("/rule-sets", headers=headers)).json()[0]["id"]

    class DeadMarketData:
        async def get_bars(self, ticker, limit):
            raise RuntimeError("provider down")

        async def get_news(self, ticker, since):
            return []

    monkeypatch.setattr(
        "app.api.routes.build_services",
        lambda s: _replace(_build(s), market_data=DeadMarketData()),
    )
    response = await client.post(
        "/backtest",
        headers=headers,
        json={
            "ticker": "AAPL",
            "rule_set_id": rule_id,
            "bars": 100,
            "horizon_bars": 10,
        },
    )
    assert response.status_code == 503, response.text


async def test_onboarding_preference_is_per_user_and_persists(api):
    client, _, _ = api
    owner = await register(client)
    other = await register(client, "other@example.com")
    assert (await client.get("/auth/me/preferences")).status_code == 401

    async def completed(headers):
        response = await client.get("/auth/me/preferences", headers=headers)
        assert response.status_code == 200
        return response.json()["onboarding_completed"]

    assert await completed(owner) is False
    done = await client.put(
        "/auth/me/preferences", headers=owner, json={"onboarding_completed": True}
    )
    assert done.status_code == 200 and done.json() == {"onboarding_completed": True}
    assert await completed(owner) is True
    assert await completed(other) is False  # per user
    await client.put(
        "/auth/me/preferences", headers=owner, json={"onboarding_completed": False}
    )
    assert await completed(owner) is False
