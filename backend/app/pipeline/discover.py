"""Discover: a scanned, limited universe of stocks for exploration.

Not a market-wide screener and not a recommendation list: a configurable set
of liquid US stocks is scanned in the background at most every few minutes
(never per page view), using the light outlook (price history and Alpaca
headlines only) so the whole universe fits inside the free-tier rate limits.
Results carry the scan time and the universe they cover.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.domain import utcnow
from app.pipeline.outlook import TickerOutlook, cached_outlook
from app.services.base import normalize_ticker

logger = logging.getLogger(__name__)

DEFAULT_UNIVERSE: tuple[str, ...] = (
    "AAPL",
    "MSFT",
    "NVDA",
    "AMZN",
    "GOOGL",
    "META",
    "TSLA",
    "AVGO",
    "JPM",
    "V",
    "MA",
    "UNH",
    "XOM",
    "JNJ",
    "PG",
    "HD",
    "COST",
    "LLY",
    "ABBV",
    "MRK",
    "PEP",
    "KO",
    "WMT",
    "BAC",
    "NFLX",
    "AMD",
    "INTC",
    "CRM",
    "ORCL",
    "ADBE",
    "CSCO",
    "QCOM",
    "TXN",
    "MU",
    "DIS",
    "NKE",
    "BA",
    "CAT",
    "GE",
    "IBM",
    "UBER",
    "PLTR",
    "PFE",
    "T",
    "CVX",
)
_CONCURRENCY = 4


# A compact horizon reading for the Discover list.
@dataclass(frozen=True, slots=True)
class DiscoverHorizon:
    key: str
    direction: str
    score: int
    signal_strength: int
    reliability: str
    assessment: str


# One stock in the Discover scan.
@dataclass(frozen=True, slots=True)
class DiscoverRow:
    ticker: str
    name: str
    price: float | None
    change_pct: float | None
    relative_volume: float | None
    horizons: list[DiscoverHorizon]
    news_count: int  # company headlines in the last day
    top_headline: str | None
    warnings: int
    as_of: datetime | None


# The latest scan results and whether a scan is running right now.
@dataclass(slots=True)
class ScanState:
    universe: tuple[str, ...]
    rows: list[DiscoverRow] = field(default_factory=list)
    scanned_at: datetime | None = None
    scanning: bool = False
    failed: list[str] = field(default_factory=list)
    task: asyncio.Task | None = None


def parse_universe(raw: str) -> tuple[str, ...]:
    """Comma-separated tickers from settings; invalid ones are dropped."""
    picked = [normalize_ticker(t) for t in raw.split(",")] if raw.strip() else []
    clean = tuple(dict.fromkeys(t for t in picked if t))
    return clean or DEFAULT_UNIVERSE


# Shrinks a full outlook into the compact row Discover shows.
def row_from_outlook(o: TickerOutlook) -> DiscoverRow:
    day_ago = (o.as_of or utcnow()) - timedelta(days=1)
    recent = [h for h in o.headlines if h.published_at >= day_ago]
    return DiscoverRow(
        ticker=o.ticker,
        name=o.name,
        price=o.price,
        change_pct=o.change_pct,
        relative_volume=o.relative_volume,
        horizons=[
            DiscoverHorizon(
                h.key,
                h.direction,
                h.score,
                h.signal_strength,
                h.reliability,
                h.assessment,
            )
            for h in o.horizons
        ],
        news_count=len(recent),
        top_headline=recent[0].headline if recent else None,
        warnings=sum(
            1 for h in o.horizons for w in h.warnings if w.severity == "warning"
        )
        + len(o.warnings),
        as_of=o.as_of,
    )


_STATES: dict[tuple, ScanState] = {}


# Identifies a scan by event loop, provider selection and stock list.
def _key(services, universe: tuple[str, ...]) -> tuple:
    loop = asyncio.get_running_loop()
    selection = tuple(sorted(getattr(services, "selection", {}).items()))
    return (id(loop), selection, universe)


# Scans every stock in the universe a few at a time (to respect provider
# rate limits) and stores the rows when done.
async def _scan(state: ScanState, services) -> None:
    gate = asyncio.Semaphore(_CONCURRENCY)

    # Builds the row for one stock, or None if its outlook failed.
    async def one(ticker: str) -> DiscoverRow | None:
        async with gate:
            try:
                names = await services.market_data.search_symbols(ticker, 1)
                name = names[0].name if names and names[0].symbol == ticker else ""
                outlook = await cached_outlook(ticker, services, light=True, name=name)
                return row_from_outlook(outlook)
            except Exception:  # noqa: BLE001 - one ticker must not stop the scan
                logger.warning("Discover scan failed for %s", ticker, exc_info=True)
                return None

    try:
        results = await asyncio.gather(*(one(t) for t in state.universe))
        state.rows = [r for r in results if r is not None]
        state.failed = [t for t, r in zip(state.universe, results) if r is None]
        state.scanned_at = utcnow()
    finally:
        state.scanning = False


def scan_state(services, universe: tuple[str, ...], refresh: timedelta) -> ScanState:
    """Current results; starts a background scan if none exists or it is stale.

    Never blocks on the scan itself, so opening the page is instant and many
    viewers trigger at most one scan per refresh interval.
    """
    key = _key(services, universe)
    state = _STATES.get(key)
    if state is None:
        state = _STATES[key] = ScanState(universe=universe)
    stale = state.scanned_at is None or utcnow() - state.scanned_at >= refresh
    if stale and not state.scanning:
        state.scanning = True
        state.task = asyncio.get_running_loop().create_task(_scan(state, services))
    return state


# Forgets all scans (used by tests).
def clear_scans() -> None:
    _STATES.clear()
