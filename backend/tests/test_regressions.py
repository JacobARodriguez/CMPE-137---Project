"""Focused audit regressions without external services."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.config import Settings
from app.domain import CatalystSource, Combinator, RuleSet, RuleSpec, RuleType, utcnow
from app.pipeline.catalysts import (
    catalyst_from_earnings,
    catalyst_from_insider,
    catalyst_from_news,
    catalyst_from_options_flow,
)
from app.pipeline.ranking import build_ranker
from app.pipeline.rules import evaluate_rule_set
from app.pipeline.runner import PipelineRunner, group_watchers
from app.pipeline.windows import InMemoryWindowStore, RedisWindowStore
from app.services._series import generate_bars, mock_direction
from app.services.base import (
    EarningsSurprise,
    InsiderTransaction,
    NewsItem,
    OptionsFlowEvent,
)
from app.services.mocks import MockMaterialityScorer
from app.services.registry import build_services
from tests.test_pipeline import DEFAULT_RULES


async def test_repeated_poll_cycles_do_not_alert_again():
    runner = PipelineRunner(
        build_services(Settings(_env_file=None)), InMemoryWindowStore(), build_ranker()
    )
    watchers = group_watchers([("AAPL", 1, DEFAULT_RULES)])
    first, _ = await runner.run_cycle(watchers)
    second, _ = await runner.run_cycle(watchers)
    assert first
    assert second == []


async def test_shared_fingerprint_preserves_each_owners_profile_id():
    runner = PipelineRunner(
        build_services(Settings(_env_file=None)), InMemoryWindowStore(), build_ranker()
    )
    watchers = group_watchers(
        [("AAPL", 1, DEFAULT_RULES), ("AAPL", 2, replace(DEFAULT_RULES, id=42))]
    )
    alerts, _ = await runner.run_cycle(watchers)
    assert {(a.user_id, a.rule_set_id) for a in alerts} == {(1, 1), (2, 42)}


async def test_event_identity_ignores_detection_time_but_distinguishes_events(
    monkeypatch,
):
    now = utcnow()
    earnings = EarningsSurprise("AAPL", "2026Q3", 1.2, 1.0, now)
    insider = InsiderTransaction("AAPL", "Officer", True, 100000, now)
    flow = OptionsFlowEvent("AAPL", 100000, mock_direction("AAPL"), "AAPL C", now)
    news = NewsItem(
        "AAPL",
        "Raises guidance",
        "material 8-k buyback",
        now,
        "https://example.invalid/story",
    )

    async def detect():
        return [
            catalyst_from_earnings(earnings),
            catalyst_from_insider(insider, CatalystSource.UNUSUAL_WHALES),
            catalyst_from_options_flow(flow),
            await catalyst_from_news(news, MockMaterialityScorer()),
        ]

    first = await detect()
    monkeypatch.setattr(
        "app.pipeline.catalysts.utcnow", lambda: now + timedelta(minutes=5)
    )
    second = await detect()
    assert [c.id for c in first] == [c.id for c in second]
    assert all(len(c.id) == 64 for c in first)
    assert (
        catalyst_from_options_flow(
            replace(flow, observed_at=now + timedelta(seconds=1))
        ).id
        != first[2].id
    )
    assert catalyst_from_earnings(replace(earnings, period="2026Q4")).id != first[0].id


class FakeRedis:
    """Only the hash/SET contract the store needs; never a Redis server."""

    def __init__(self):
        self.seen = set()
        self.hashes = {}

    async def set(self, key, value, *, nx, ex):
        assert nx and ex == 172800
        if key in self.seen:
            return False
        self.seen.add(key)
        return True

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    async def expire(self, *args):
        pass

    async def hgetall(self, key):
        return self.hashes.get(key, {})

    async def hdel(self, key, field):
        self.hashes.get(key, {}).pop(field, None)


@pytest.mark.parametrize("redis", [False, True])
async def test_window_redetection_does_not_extend_or_reopen(redis):
    store = RedisWindowStore(FakeRedis()) if redis else InMemoryWindowStore()
    event = EarningsSurprise("AAPL", "2026Q3", 1.2, 1.0, utcnow())
    first = catalyst_from_earnings(event)
    await store.open_window(first)
    later = replace(
        first, window_expires_at=first.window_expires_at + timedelta(hours=1)
    )
    await store.open_window(later)
    active = await store.active("AAPL")
    assert len(active) == 1
    assert active[0].window_expires_at == first.window_expires_at
    await store.close("AAPL", first.id)
    await store.open_window(later)
    assert await store.active("AAPL") == []


@pytest.mark.parametrize(
    "kind,params",
    [
        (RuleType.ORB, {"minutes": "bad"}),
        (RuleType.ORB, {"threshold_pct": float("nan")}),
        (RuleType.EMA_CROSS, {"fast": 30, "slow": 2}),
        (RuleType.VOLUME_SPIKE, {"multiple": float("inf")}),
        (RuleType.VWAP_RECLAIM, {"lookback": 0}),
        ("unsupported", {}),
    ],
)
async def test_legacy_invalid_rules_fail_closed(kind, params):
    rules = RuleSet(
        name="Legacy",
        combinator=Combinator.OR,
        rules=(RuleSpec(RuleType.ORB), RuleSpec(kind, params)),
    )
    assert not evaluate_rule_set(
        generate_bars("AAPL", 120), rules, mock_direction("AAPL")
    ).confirmed


@pytest.mark.parametrize(
    "kind,params", [("unsupported", {}), ("orb", [1]), ("ema_cross", {"fast": 0})]
)
async def test_malformed_stored_profiles_do_not_break_fanout(kind, params):
    from app.db.models import RuleRow, RuleSetRow
    from app.repository import rule_set_to_domain

    row = RuleSetRow(id=10, user_id=2, name="Legacy", combinator="and")
    row.rules = [
        RuleRow(type="orb", params={}, enabled=True),
        RuleRow(type=kind, params=params, enabled=True),
    ]
    rules = rule_set_to_domain(row)
    runner = PipelineRunner(
        build_services(Settings(_env_file=None)), InMemoryWindowStore(), build_ranker()
    )
    alerts, report = await runner.run_cycle(
        group_watchers(
            [
                ("AAPL", 1, DEFAULT_RULES),
                ("AAPL", 2, rules),
            ]
        )
    )
    assert report.errors == []
    assert alerts and {a.user_id for a in alerts} == {1}
