"""Per-ticker outlook route: the dashboard card and detail page data."""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.market import _services, _ticker
from app.config import Settings, get_settings
from app.db.models import AlertRow, User
from app.db.session import get_session
from app.domain import utcnow
from app.pipeline.outlook import cached_outlook
from app.schemas import LatestAlertResponse, TickerOutlookResponse
from app.services.registry import ServiceBundle

outlook_router = APIRouter(prefix="/outlook", tags=["outlook"])

LATEST_ALERT_WINDOW = timedelta(days=7)
# The sources an outlook reads; options flow is excluded (still a mock).
_SOURCES = ("market_data", "fundamentals", "filings")


def price_label(provider: str, market_open: bool, settings: Settings) -> str:
    """What the price on screen actually is. Never claims real-time: the free
    feeds are delayed and single-venue."""
    if provider == "mock":
        return "Simulated data (no market data key configured)"
    feed = settings.alpaca_feed.upper()
    if market_open:
        return f"Delayed about {settings.alpaca_data_delay_minutes} min · {feed} data"
    return f"Last session close · {feed} data"


@outlook_router.get("/{ticker}", response_model=TickerOutlookResponse)
async def ticker_outlook(
    ticker: str = Depends(_ticker),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    services: ServiceBundle = Depends(_services),
    settings: Settings = Depends(get_settings),
) -> TickerOutlookResponse:
    """Bullish / bearish / neutral read for the next day, week and month.

    Works for any valid ticker and whether or not the market is open; with the
    market closed it reads the most recent completed session.
    """
    outlook = await cached_outlook(ticker, services)
    alert = await session.scalar(
        select(AlertRow)
        .where(
            AlertRow.user_id == user.id,
            AlertRow.ticker == ticker,
            AlertRow.status == "confirmed",
            AlertRow.created_at >= utcnow() - LATEST_ALERT_WINDOW,
        )
        .order_by(AlertRow.created_at.desc())
        .limit(1)
    )
    return TickerOutlookResponse(
        **asdict(outlook),
        latest_alert=LatestAlertResponse(
            direction=alert.direction,
            confidence=alert.confidence,
            why=alert.why,
            catalyst_type=alert.catalyst_type,
            created_at=alert.created_at,
        )
        if alert is not None
        else None,
        providers={k: services.selection.get(k, "") for k in _SOURCES},
        price_label=price_label(
            services.selection.get("market_data", ""), outlook.market_open, settings
        ),
    )
