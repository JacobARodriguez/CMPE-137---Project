"""Market overview cards: S&P 500, Nasdaq-100, Dow and volatility.

The free Alpaca plan carries stocks and ETFs, not index levels, so each card
measures a liquid ETF and says so. VIXY in particular holds VIX futures: it
moves with expected volatility but is not the VIX index, and the label is
explicit about that. Nothing is shown for a card whose data did not load.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime

from app.services.base import MarketSnapshot

# (key, display name, ETF symbol, plain description of the proxy)
INDICATORS: tuple[tuple[str, str, str, str], ...] = (
    ("sp500", "S&P 500", "SPY", "Measured with SPY, an ETF that tracks the S&P 500"),
    (
        "nasdaq",
        "Nasdaq-100",
        "QQQ",
        "Measured with QQQ, an ETF that tracks the Nasdaq-100 (not the Nasdaq "
        "Composite)",
    ),
    ("dow", "Dow Jones", "DIA", "Measured with DIA, an ETF that tracks the Dow"),
    (
        "volatility",
        "Volatility (VIX)",
        "VIXY",
        "Measured with VIXY, a fund holding VIX futures. It rises when traders "
        "expect bigger swings, but it is not the VIX index itself",
    ),
)


# One market overview tile (index, ETF proxy, price, daily change).
@dataclass(frozen=True, slots=True)
class Indicator:
    key: str
    name: str
    symbol: str
    proxy: str | None
    value: float | None
    change_pct: float | None
    basis: str  # "today so far" | "last session" | "unavailable"
    as_of: datetime | None
    data_label: str
    provider: str


# Builds an overview tile from an ETF snapshot.
def indicator_from_snapshot(
    key: str,
    name: str,
    symbol: str,
    proxy: str,
    snapshot: MarketSnapshot | None,
    *,
    market_open: bool,
    provider: str,
) -> Indicator:
    if snapshot is None:
        return Indicator(
            key,
            name,
            symbol,
            proxy,
            None,
            None,
            "unavailable",
            None,
            "Data unavailable",
            provider,
        )
    if market_open and snapshot.price is not None:
        value, basis = snapshot.price, "today so far"
    else:
        # Closed: compare the last session's close with the one before, not a
        # stray after-hours trade.
        value, basis = snapshot.day_close or snapshot.price, "last session"
    change = None
    if value is not None and snapshot.prev_close:
        change = round((value / snapshot.prev_close - 1) * 100, 2)
    if provider == "mock":
        label = "Simulated data"
    elif basis == "last session":
        label = "Last session close"
    elif snapshot.realtime:
        label = f"Real-time, {snapshot.coverage}"
    else:
        label = f"Delayed {snapshot.delay_minutes} min"
    return Indicator(
        key,
        name,
        symbol,
        proxy,
        value,
        change,
        basis,
        snapshot.as_of,
        label,
        provider,
    )


# Loads all overview tiles at once (failures become "not available").
async def market_overview(services, *, market_open: bool) -> list[Indicator]:
    snapshots = await asyncio.gather(
        *(services.market_data.get_snapshot(symbol) for _, _, symbol, _ in INDICATORS),
        return_exceptions=True,
    )
    provider = getattr(services, "selection", {}).get("market_data", "")
    return [
        indicator_from_snapshot(
            key,
            name,
            symbol,
            proxy,
            None if isinstance(snap, BaseException) else snap,
            market_open=market_open,
            provider=provider,
        )
        for (key, name, symbol, proxy), snap in zip(INDICATORS, snapshots)
    ]
