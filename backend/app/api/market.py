"""Read-only, per-ticker market, company and filing data.

These routes are the only way a client sees provider data outside of alerts,
and they go through the same `ServiceBundle` and shared HTTP layer as the poll
loop: same credentials, cache, rate limits and mock fallback. Provider keys
never leave the backend.

Authentication is required so anonymous callers cannot spend the free-tier
quota the poll loop depends on.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.api.deps import get_current_user
from app.config import Settings, get_settings
from app.domain import utcnow
from app.schemas import (
    BarResponse,
    BarsResponse,
    CompanyProfileResponse,
    FilingResponse,
    MarketIndicatorResponse,
    MarketSessionResponse,
    MarketSnapshotResponse,
    NewsItemResponse,
    ScheduledEarningsResponse,
    SymbolMatchResponse,
)
from app.services.base import NewsItem, normalize_ticker
from app.services.exchange_calendar import SessionState, load_session
from app.services.registry import ServiceBundle, build_services
from app.services.symbol_search import MAX_QUERY_LENGTH

market_router = APIRouter(
    prefix="/market",
    tags=["market"],
    dependencies=[Depends(get_current_user)],
)

SUPPORTED_FORMS = frozenset(
    {"4", "8-K", "10-K", "10-Q", "4/A", "8-K/A", "10-K/A", "10-Q/A"}
)
DEFAULT_FORMS = ("8-K", "10-K", "10-Q", "4")


# Validates and normalises the {ticker} path value (422 if invalid).
def _ticker(ticker: str = Path(max_length=16)) -> str:
    symbol = normalize_ticker(ticker)
    if symbol is None:
        raise HTTPException(422, f"Invalid ticker symbol: {ticker!r}")
    return symbol


# Like _ticker, but also accepts an SEC CIK number.
def _ticker_or_cik(ticker: str = Path(max_length=16)) -> str:
    raw = ticker.strip()
    if raw.isdigit() and len(raw) <= 10:
        return raw
    return _ticker(raw)


# Dependency that provides the data providers chosen by the settings.
def _services(settings: Settings = Depends(get_settings)) -> ServiceBundle:
    return build_services(settings)


# Key used to drop duplicate headlines between providers.
def _news_key(item: NewsItem) -> str:
    return " ".join(item.headline.lower().split())


def session_response(s: SessionState) -> MarketSessionResponse:
    """Serialise a session state; shared by the route and contract fixtures."""
    return MarketSessionResponse(
        server_time=s.now,
        timezone="America/New_York",
        market="US equities",
        state=s.state,
        closed_reason=s.closed_reason,
        holiday_name=s.holiday_name,
        early_close_today=bool(s.today and s.today.early_close),
        last_completed_session=s.last_completed.day if s.last_completed else None,
        next_open=s.next_open,
        next_close=s.next_close,
        segments=[asdict(seg) for seg in s.segments],
        offsets=[asdict(o) for o in s.offsets],
        trading_days=[
            {
                "date": d.day,
                "open": d.open,
                "close": d.close,
                "extended_open": d.extended_open,
                "extended_close": d.extended_close,
                "early_close": d.early_close,
            }
            for d in s.trading_days
        ],
        closures=[{"date": d, "name": n} for d, n in s.closures],
        valid_until=s.segments[-1].end if s.segments else s.now,
        source=s.source,
    )


@market_router.get("/overview", response_model=list[MarketIndicatorResponse])
async def overview(
    services: ServiceBundle = Depends(_services),
) -> list[MarketIndicatorResponse]:
    """S&P 500, Nasdaq-100, Dow and volatility, each measured with an ETF."""
    from app.pipeline.market_overview import market_overview

    session = await load_session(services.market_data)
    items = await market_overview(services, market_open=session.state == "regular")
    return [MarketIndicatorResponse(**asdict(i)) for i in items]


@market_router.get("/session", response_model=MarketSessionResponse)
async def market_session(
    services: ServiceBundle = Depends(_services),
) -> MarketSessionResponse:
    """US market session, New York time, and the schedule ahead."""
    return session_response(await load_session(services.market_data))


@market_router.get("/search", response_model=list[SymbolMatchResponse])
async def search(
    q: str = Query(default="", max_length=MAX_QUERY_LENGTH),
    limit: int = Query(default=10, ge=1, le=25),
    services: ServiceBundle = Depends(_services),
) -> list[SymbolMatchResponse]:
    """Ticker autocomplete: matches by ticker prefix or company name.

    Searches an in-memory copy of the tradable-asset list (refreshed daily), so
    calling this on every keystroke spends no provider quota.
    """
    matches = await services.market_data.search_symbols(q, limit)
    provider = services.selection["market_data"]
    return [SymbolMatchResponse(provider=provider, **asdict(m)) for m in matches]


@market_router.get("/{ticker}/snapshot", response_model=MarketSnapshotResponse)
async def snapshot(
    ticker: str = Depends(_ticker),
    services: ServiceBundle = Depends(_services),
) -> MarketSnapshotResponse:
    """Latest trade/quote and daily bar, labelled real-time or delayed."""
    result = await services.market_data.get_snapshot(ticker)
    if result is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No snapshot for {ticker} (unknown symbol or provider unavailable)",
        )
    return MarketSnapshotResponse(
        provider=services.selection["market_data"],
        **asdict(result),
    )


@market_router.get("/{ticker}/bars", response_model=BarsResponse)
async def bars(
    ticker: str = Depends(_ticker),
    limit: int = Query(default=200, ge=1, le=2000),
    services: ServiceBundle = Depends(_services),
) -> BarsResponse:
    """Historical one-minute bars, most recent last."""
    series = await services.market_data.get_bars(ticker, limit)
    return BarsResponse(
        ticker=ticker,
        provider=services.selection["market_data"],
        delay_minutes=getattr(services.market_data, "bars_delay_minutes", 0),
        bars=[
            BarResponse(
                ts=b.ts,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
            )
            for b in series[-limit:]
        ],
    )


@market_router.get("/{ticker}/news", response_model=list[NewsItemResponse])
async def news(
    ticker: str = Depends(_ticker),
    hours: int = Query(default=72, ge=1, le=720),
    services: ServiceBundle = Depends(_services),
) -> list[NewsItemResponse]:
    """Company news from Alpaca and Finnhub, newest first, duplicates removed."""
    since = utcnow() - timedelta(hours=hours)
    alpaca_news, finnhub_news = await asyncio.gather(
        services.market_data.get_news(ticker, since),
        services.fundamentals.get_company_news(ticker, since),
    )
    sources = (
        (services.selection["market_data"], alpaca_news),
        (services.selection["fundamentals"], finnhub_news),
    )
    merged: dict[str, NewsItemResponse] = {}
    for provider, items in sources:
        for item in items:
            # The same wire story often arrives through both providers.
            merged.setdefault(
                _news_key(item),
                NewsItemResponse(
                    ticker=ticker,
                    provider=provider,
                    headline=item.headline,
                    summary=item.body,
                    published_at=item.published_at,
                    url=item.url,
                ),
            )
    return sorted(merged.values(), key=lambda n: n.published_at, reverse=True)


# GET /market/{ticker}/profile: company facts (404 if unknown).
@market_router.get("/{ticker}/profile", response_model=CompanyProfileResponse)
async def profile(
    ticker: str = Depends(_ticker),
    services: ServiceBundle = Depends(_services),
) -> CompanyProfileResponse:
    result = await services.fundamentals.get_company_profile(ticker)
    if result is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No company profile for {ticker} (unknown symbol or provider unavailable)",
        )
    return CompanyProfileResponse(
        provider=services.selection["fundamentals"],
        **asdict(result),
    )


@market_router.get("/{ticker}/earnings", response_model=list[ScheduledEarningsResponse])
async def upcoming_earnings(
    ticker: str = Depends(_ticker),
    days: int = Query(default=30, ge=0, le=90),
    services: ServiceBundle = Depends(_services),
) -> list[ScheduledEarningsResponse]:
    """Scheduled, not-yet-reported earnings releases."""
    rows = await services.fundamentals.get_upcoming_earnings(ticker, days)
    provider = services.selection["fundamentals"]
    return [
        ScheduledEarningsResponse(
            provider=provider,
            **asdict(r),
        )
        for r in rows
    ]


@market_router.get("/{ticker}/filings", response_model=list[FilingResponse])
async def filings(
    ticker: str = Depends(_ticker_or_cik),
    forms: list[str] | None = Query(default=None),
    days: int = Query(default=365, ge=1, le=3650),
    services: ServiceBundle = Depends(_services),
) -> list[FilingResponse]:
    """SEC filings by ticker or CIK. `forms` may repeat; defaults to all four."""
    requested = tuple(f.strip().upper() for f in forms) if forms else DEFAULT_FORMS
    unsupported = sorted(set(requested) - SUPPORTED_FORMS)
    if unsupported:
        raise HTTPException(
            422,
            f"Unsupported form type(s): {', '.join(unsupported)}. "
            f"Supported: {', '.join(sorted(SUPPORTED_FORMS))}",
        )
    rows = await services.filings.get_filings(
        ticker, utcnow() - timedelta(days=days), requested
    )
    provider = services.selection["filings"]
    return [
        FilingResponse(
            ticker=r.ticker,
            company=r.company,
            provider=provider,
            form=r.form,
            items=list(r.items),
            summary=r.summary,
            filed_at=r.filed_at,
            report_date=r.report_date,
            accession_no=r.accession_no,
            url=r.url,
        )
        for r in rows
    ]
