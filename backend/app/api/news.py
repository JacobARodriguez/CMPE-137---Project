"""News & Filings page: watchlist news, market news and SEC filings.

Reuses the existing provider services (and their caches and rate limits);
no new data pipeline. Original articles and filings are linked, not copied.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.market import _services
from app.db.models import User, WatchlistItem
from app.db.session import get_session
from app.domain import utcnow
from app.pipeline.news import build_articles
from app.schemas import FilingFeedResponse, NewsFeedResponse
from app.services.base import normalize_ticker
from app.services.registry import ServiceBundle

news_router = APIRouter(tags=["news"])

PAGE_FORMS = (
    "8-K",
    "10-K",
    "10-Q",
    "4",
    "S-1",
    "S-3",
    "SC 13D",
    "SC 13G",
    "SCHEDULE 13D",
    "SCHEDULE 13G",
)
SENTIMENTS = {"positive", "negative", "neutral", "uncertain"}
# Form 4 documents parsed per request; each is one SEC request (cached for a
# week), so this keeps a cold page inside SEC's fair-access rate.
MAX_FORM4_DETAILS = 12
_CONCURRENCY = 3

FORM_DESCRIPTIONS = {
    "4": "An insider (executive, director or 10% owner) reported a trade in "
    "the company's shares.",
    "8-K": "The company reported a major event, such as results, a deal or a "
    "leadership change.",
    "10-Q": "Quarterly financial report.",
    "10-K": "Annual financial report, the most detailed yearly filing.",
    "S-1": "Registration of new shares, often for an initial public offering.",
    "S-3": "Registration allowing the company to sell more shares later, "
    "which can dilute existing shareholders.",
    "SC 13D": "An investor now owns more than 5% and may try to influence the company.",
    "SC 13G": "A passive investor now owns more than 5%.",
}
FORM_DESCRIPTIONS["SCHEDULE 13D"] = FORM_DESCRIPTIONS["SC 13D"]
FORM_DESCRIPTIONS["SCHEDULE 13G"] = FORM_DESCRIPTIONS["SC 13G"]


# The user's watched tickers.
async def _watchlist(session: AsyncSession, user: User) -> list[str]:
    return list(
        await session.scalars(
            select(WatchlistItem.ticker)
            .where(WatchlistItem.user_id == user.id)
            .order_by(WatchlistItem.ticker)
        )
    )


# Which tickers to fetch: the requested one (if valid and watched) or the
# whole watchlist.
def _ticker_filter(ticker: str | None, watched: list[str]) -> list[str]:
    if not ticker:
        return watched
    symbol = normalize_ticker(ticker)
    if symbol is None:
        raise HTTPException(422, f"Invalid ticker symbol: {ticker!r}")
    return [symbol]


@news_router.get("/news", response_model=NewsFeedResponse)
async def news_feed(
    scope: str = Query(default="watchlist", pattern="^(watchlist|market)$"),
    ticker: str | None = Query(default=None, max_length=16),
    sentiment: str | None = Query(default=None),
    source: str | None = Query(default=None, max_length=80),
    days: int = Query(default=7, ge=1, le=30),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    services: ServiceBundle = Depends(_services),
) -> NewsFeedResponse:
    """Watchlist news ("For you") or general market news, de-duplicated."""
    if sentiment is not None and sentiment not in SENTIMENTS:
        raise HTTPException(422, f"sentiment must be one of {sorted(SENTIMENTS)}")
    now = utcnow()
    since = now - timedelta(days=days)
    rows = []
    if scope == "market":
        items = await services.fundamentals.get_market_news(80)
        provider = services.selection.get("fundamentals", "")
        rows = [(i, provider, "", "") for i in items if i.published_at >= since]
        note = (
            "General market headlines from Finnhub. Tone reflects the wording "
            "of each headline, not its likely market impact."
        )
    else:
        tickers = _ticker_filter(ticker, await _watchlist(session, user))
        gate = asyncio.Semaphore(_CONCURRENCY)

        # Fetches Alpaca news, Finnhub news and the profile for one ticker.
        async def one(t: str):
            async with gate:
                alpaca, finnhub, profile = await asyncio.gather(
                    services.market_data.get_news(t, since),
                    services.fundamentals.get_company_news(t, since),
                    services.fundamentals.get_company_profile(t),
                    return_exceptions=True,
                )

            # A gathered result, or `empty` if it failed.
            def ok(v, empty):
                return empty if isinstance(v, BaseException) or v is None else v

            name = getattr(ok(profile, None), "name", "") or ""
            return [
                (i, services.selection.get("market_data", ""), t, name)
                for i in ok(alpaca, [])
            ] + [
                (i, services.selection.get("fundamentals", ""), t, name)
                for i in ok(finnhub, [])
            ]

        for chunk in await asyncio.gather(*(one(t) for t in tickers)):
            rows += chunk
        note = (
            "Headlines that name your watchlist companies. Tone reflects the "
            "wording of each headline, not its likely market impact; "
            '"uncertain" means the wording points both ways.'
        )
    articles = build_articles(rows)
    sources = sorted({a.source for a in articles if a.source}, key=str.lower)
    if sentiment:
        articles = [a for a in articles if a.sentiment == sentiment]
    if source:
        articles = [a for a in articles if a.source.lower() == source.lower()]
    return NewsFeedResponse(
        scope=scope,
        generated_at=now,
        articles=[asdict(a) for a in articles],
        sources=sources,
        note=note,
    )


@news_router.get("/filings", response_model=FilingFeedResponse)
async def filing_feed(
    ticker: str | None = Query(default=None, max_length=16),
    days: int = Query(default=30, ge=1, le=365),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    services: ServiceBundle = Depends(_services),
) -> FilingFeedResponse:
    """Recent SEC filings for watchlist companies, with Form 4 details."""
    tickers = _ticker_filter(ticker, await _watchlist(session, user))
    now = utcnow()
    results = await asyncio.gather(
        *(
            services.filings.get_filings(t, now - timedelta(days=days), PAGE_FORMS)
            for t in tickers
        ),
        return_exceptions=True,
    )
    filings = sorted(
        (f for r in results if not isinstance(r, BaseException) for f in r),
        key=lambda f: f.filed_at,
        reverse=True,
    )
    form4s = [f for f in filings if f.form.split("/")[0] == "4"][:MAX_FORM4_DETAILS]
    gate = asyncio.Semaphore(_CONCURRENCY)

    # Fetches Form 4 details, a few at a time.
    async def details(f):
        async with gate:
            return await services.filings.get_form4_details(f)

    parsed = await asyncio.gather(*(details(f) for f in form4s), return_exceptions=True)
    by_accession = {
        f.accession_no: d
        for f, d in zip(form4s, parsed)
        if d is not None and not isinstance(d, BaseException)
    }
    items = []
    for f in filings:
        detail = by_accession.get(f.accession_no)
        base = f.form.split("/")[0]
        items.append(
            {
                "ticker": f.ticker,
                "company": f.company,
                "form": f.form,
                "filed_at": f.filed_at,
                "report_date": f.report_date,
                "accession_no": f.accession_no,
                "description": FORM_DESCRIPTIONS.get(base, "An official SEC filing."),
                "summary": f.summary,
                "insider": {
                    "owner": detail.owner,
                    "role": detail.role,
                    "summary": detail.summary,
                    "trades": [
                        {**asdict(t), "value_usd": t.value_usd} for t in detail.trades
                    ],
                }
                if detail
                else None,
                "url": f.url,
            }
        )
    return FilingFeedResponse(
        generated_at=now,
        filings=items,
        note=(
            "From SEC EDGAR. Form 4 details are read from the filing itself for "
            f"the {MAX_FORM4_DETAILS} most recent; others show the filing "
            "description only."
        ),
    )
