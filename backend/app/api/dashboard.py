"""Dashboard summary: market overview, daily briefing and "needs attention".

Everything here is derived from data the app already fetches (cached
outlooks, SEC filing index, ETF snapshots); this route adds no new provider.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.market import _services
from app.db.models import OutlookHistoryRow, User, WatchlistItem
from app.db.session import get_session
from app.domain import utcnow
from app.pipeline.briefing import build_briefing
from app.pipeline.market_overview import market_overview
from app.pipeline.outlook import TickerOutlook, cached_outlook
from app.schemas import DashboardSummaryResponse
from app.services.exchange_calendar import NY, load_session
from app.services.registry import ServiceBundle

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])

# Filing types worth surfacing as a development.
ATTENTION_FORMS = ("8-K", "4", "10-Q", "10-K", "S-1", "S-3", "SC 13D", "SC 13G")
FILING_LOOKBACK = timedelta(days=3)
# Outlooks computed at once; keeps a cold dashboard inside provider limits.
MAX_CONCURRENT_OUTLOOKS = 3


async def record_history(
    session: AsyncSession, outlooks: dict[str, TickerOutlook]
) -> dict[tuple[str, str], str]:
    """Store today's directions; return each ticker/horizon's previous one."""
    previous: dict[tuple[str, str], str] = {}
    for ticker, o in outlooks.items():
        if o.session_date is None:
            continue
        rows = (
            await session.scalars(
                select(OutlookHistoryRow)
                .where(OutlookHistoryRow.ticker == ticker)
                .order_by(OutlookHistoryRow.session_date.desc())
                .limit(12)
            )
        ).all()
        by_key = {(r.horizon, r.session_date): r for r in rows}
        for h in o.horizons:
            earlier = [
                r
                for r in rows
                if r.horizon == h.key and r.session_date < o.session_date
            ]
            if earlier:
                previous[(ticker, h.key)] = earlier[0].direction
            row = by_key.get((h.key, o.session_date))
            if row is None:
                session.add(
                    OutlookHistoryRow(
                        ticker=ticker,
                        horizon=h.key,
                        session_date=o.session_date,
                        direction=h.direction,
                        score=h.score,
                    )
                )
            else:
                row.direction, row.score = h.direction, h.score
    await session.commit()
    return previous


# GET /dashboard/summary: market overview tiles, the written briefing and
# the needs-attention list for the user's watchlist.
@dashboard_router.get("/summary", response_model=DashboardSummaryResponse)
async def dashboard_summary(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    services: ServiceBundle = Depends(_services),
) -> DashboardSummaryResponse:
    tickers = list(
        await session.scalars(
            select(WatchlistItem.ticker)
            .where(WatchlistItem.user_id == user.id)
            .order_by(WatchlistItem.ticker)
        )
    )
    now = utcnow()
    market = await load_session(services.market_data, now)
    market_open = market.state == "regular"

    gate = asyncio.Semaphore(MAX_CONCURRENT_OUTLOOKS)

    # One ticker's outlook (from the shared cache), a few at a time.
    async def one(ticker: str):
        async with gate:
            return await cached_outlook(ticker, services)

    results, filing_results, overview = await asyncio.gather(
        asyncio.gather(*(one(t) for t in tickers), return_exceptions=True),
        asyncio.gather(
            *(
                services.filings.get_filings(t, now - FILING_LOOKBACK, ATTENTION_FORMS)
                for t in tickers
            ),
            return_exceptions=True,
        ),
        market_overview(services, market_open=market_open),
    )
    outlooks = {
        t: r for t, r in zip(tickers, results) if not isinstance(r, BaseException)
    }
    failed = [t for t, r in zip(tickers, results) if isinstance(r, BaseException)]
    filings = {
        t: r
        for t, r in zip(tickers, filing_results)
        if not isinstance(r, BaseException) and r
    }
    previous = await record_history(session, outlooks)
    briefing = build_briefing(
        outlooks,
        overview,
        previous=previous,
        filings=filings,
        failed=failed,
        market_open=market_open,
        today=now.astimezone(NY).date(),
    )
    return DashboardSummaryResponse(
        generated_at=now,
        market_open=market_open,
        briefing=briefing.sentences,
        attention=[asdict(i) for i in briefing.attention],
        overview=[asdict(i) for i in overview],
    )
