"""Deterministic mock providers.

Same ticker in, same data out -- no randomness across runs, so tests can assert
on exact behaviour and a demo is reproducible.

Bar generation lives in `app.services._series`; see that module for the shape
of the synthetic series and why it is built the way it is.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.domain import Bar, Direction
from app.services._series import (
    generate_bars,
    generate_daily_bars,
    mock_direction,
)
from app.services._series import (
    seed_of as _seed,
)
from app.services.base import (
    CompanyProfile,
    EarningsSurprise,
    FilingEvent,
    InsiderTransaction,
    MarketSnapshot,
    MaterialityScore,
    NewsItem,
    OptionsFlowEvent,
    OrderReceipt,
    OrderRequest,
    ScheduledEarnings,
    SymbolMatch,
)
from app.services.exchange_calendar import TradingDay, rule_trading_days
from app.services.symbol_search import rank_symbols


# Today's date at 00:00 UTC; mock events are dated relative to it.
def _midnight_utc() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


# Offline symbol universe for ticker search. Real names, so mock-mode search
# behaves like the real thing for the tickers people try first.
_MOCK_SYMBOLS = tuple(
    SymbolMatch(symbol, name, exchange)
    for symbol, name, exchange in (
        ("AAPL", "Apple Inc.", "NASDAQ"),
        ("AMD", "Advanced Micro Devices, Inc.", "NASDAQ"),
        ("AMZN", "Amazon.com, Inc.", "NASDAQ"),
        ("BRK.B", "Berkshire Hathaway Inc. Class B", "NYSE"),
        ("GOOGL", "Alphabet Inc. Class A", "NASDAQ"),
        ("JPM", "JPMorgan Chase & Co.", "NYSE"),
        ("META", "Meta Platforms, Inc. Class A", "NASDAQ"),
        ("MSFT", "Microsoft Corporation", "NASDAQ"),
        ("MU", "Micron Technology, Inc.", "NASDAQ"),
        ("NFLX", "Netflix, Inc.", "NASDAQ"),
        ("NVDA", "NVIDIA Corporation", "NASDAQ"),
        ("QQQ", "Invesco QQQ Trust, Series 1", "NASDAQ"),
        ("SPY", "SPDR S&P 500 ETF Trust", "ARCA"),
        ("TSLA", "Tesla, Inc.", "NASDAQ"),
        ("XOM", "Exxon Mobil Corporation", "NYSE"),
    )
)


class MockMarketData:
    """Stands in for Alpaca."""

    # Searches a small built-in list of real company names.
    async def search_symbols(self, query: str, limit: int) -> list[SymbolMatch]:
        return rank_symbols(_MOCK_SYMBOLS, query, limit)

    # Market calendar from the published NYSE holiday rules.
    async def get_trading_calendar(
        self, start: date, end: date
    ) -> tuple[list[TradingDay], str]:
        # The published NYSE rules are real data, not synthetic, so mock mode
        # still shows the true exchange schedule.
        return rule_trading_days(start, end), "rules"

    bars_delay_minutes = 0

    # Synthetic 1-minute bars (same ticker -> same bars every run).
    async def get_bars(self, ticker: str, limit: int) -> list[Bar]:
        return generate_bars(ticker, limit)

    # Synthetic daily bars for the outlook engine and Discover.
    async def get_daily_bars(self, ticker: str, days: int) -> list[Bar]:
        return generate_daily_bars(ticker, days)

    # A snapshot built from the latest synthetic bars.
    async def get_snapshot(self, ticker: str) -> MarketSnapshot | None:
        bars = generate_bars(ticker, 60)
        last, first = bars[-1], bars[0]
        return MarketSnapshot(
            ticker=ticker,
            price=last.close,
            bid=round(last.close - 0.01, 2),
            ask=round(last.close + 0.01, 2),
            day_open=first.open,
            day_high=max(b.high for b in bars),
            day_low=min(b.low for b in bars),
            day_volume=sum(b.volume for b in bars),
            prev_close=first.open,
            day_close=last.close,
            as_of=last.ts,
            feed="mock",
            realtime=False,
            delay_minutes=0,
            coverage="Synthetic data; no provider configured",
        )

    # Simulated headlines for roughly one ticker in three (chosen by a hash of
    # the ticker), so some stocks have news and some do not.
    async def get_news(self, ticker: str, since: datetime) -> list[NewsItem]:
        seed = _seed(ticker)
        if seed % 3 != 0:
            return []
        bullish = mock_direction(ticker) is Direction.BULLISH
        if bullish:
            headline = (
                f"{ticker} announces expanded buyback and raises full-year guidance"
            )
        else:
            headline = f"{ticker} withdraws guidance amid softening demand"
        return [
            NewsItem(
                ticker=ticker,
                headline=headline,
                body=(
                    f"{ticker} disclosed material developments in an 8-K filed "
                    "with the SEC. Management characterised the impact as "
                    "significant to full-year results."
                ),
                published_at=datetime.now(timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                - timedelta(minutes=5),
                url=f"https://example.invalid/news/{ticker.lower()}",
            )
        ]


class MockOptionsFlow:
    """Stands in for Unusual Whales."""

    # Simulated unusual options trades for some tickers.
    async def get_unusual_flow(
        self, ticker: str, since: datetime
    ) -> list[OptionsFlowEvent]:
        seed = _seed(ticker)
        if seed % 2 != 0:
            return []
        direction = mock_direction(ticker)
        side = "C" if direction is Direction.BULLISH else "P"
        return [
            OptionsFlowEvent(
                ticker=ticker,
                premium_usd=float(250_000 + seed % 750_000),
                direction=direction,
                contract=f"{ticker} {side}",
                observed_at=datetime.now(timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                - timedelta(minutes=3),
            )
        ]

    # Simulated insider trades for some tickers.
    async def get_insider_transactions(
        self, ticker: str, since: datetime
    ) -> list[InsiderTransaction]:
        seed = _seed(ticker)
        if seed % 5 != 0:
            return []
        return [
            InsiderTransaction(
                ticker=ticker,
                insider_name="J. Officer",
                is_purchase=mock_direction(ticker) is Direction.BULLISH,
                value_usd=float(120_000 + seed % 2_000_000),
                filed_at=datetime.now(timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                - timedelta(hours=2),
            )
        ]


class MockFundamentals:
    """Stands in for Finnhub."""

    # A simulated earnings beat or miss for some tickers.
    async def get_earnings_surprises(
        self, ticker: str, since: datetime
    ) -> list[EarningsSurprise]:
        seed = _seed(ticker)
        if seed % 4 != 0:
            return []
        estimate = 1.00 + (seed % 50) / 100.0
        beat = mock_direction(ticker) is Direction.BULLISH
        actual = estimate * (1.12 if beat else 0.88)
        return [
            EarningsSurprise(
                ticker=ticker,
                period="Q3",
                eps_actual=round(actual, 4),
                eps_estimate=round(estimate, 4),
                reported_at=datetime.now(timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                - timedelta(minutes=20),
            )
        ]

    # A simulated upcoming earnings date 0-44 days away.
    async def get_upcoming_earnings(
        self, ticker: str, days_ahead: int
    ) -> list[ScheduledEarnings]:
        offset = _seed(ticker) % 45
        if offset > days_ahead:
            return []
        return [
            ScheduledEarnings(
                ticker=ticker,
                report_date=(_midnight_utc() + timedelta(days=offset)).date(),
                hour="amc",
                period="Q4",
                eps_estimate=round(1.00 + (_seed(ticker) % 50) / 100.0, 2),
            )
        ]

    # Simulated company headlines (clearly labelled "simulated").
    async def get_company_news(self, ticker: str, since: datetime) -> list[NewsItem]:
        return [
            NewsItem(
                ticker=ticker,
                headline=f"{ticker} featured in sector roundup",
                body="Synthetic company news from the offline mock provider.",
                published_at=_midnight_utc() - timedelta(minutes=30),
                url=f"https://example.invalid/company-news/{ticker.lower()}",
            )
        ]

    # Simulated general market headlines.
    async def get_market_news(self, limit: int) -> list[NewsItem]:
        headlines = [
            "Stocks drift as investors await inflation data (simulated)",
            "Treasury yields edge higher ahead of Fed remarks (simulated)",
            "Oil prices steady after weekly inventory report (simulated)",
        ]
        return [
            NewsItem(
                ticker="",
                headline=h,
                body="Synthetic market news from the offline mock provider.",
                published_at=_midnight_utc() - timedelta(hours=i + 1),
                url=f"https://example.invalid/market-news/{i}",
                source="Mock wire",
            )
            for i, h in enumerate(headlines[: max(limit, 0)])
        ]

    # A placeholder profile ("<TICKER> Mock Corp.").
    async def get_company_profile(self, ticker: str) -> CompanyProfile | None:
        return CompanyProfile(
            ticker=ticker,
            name=f"{ticker} Mock Corp.",
            exchange="MOCK EXCHANGE",
            industry="Technology",
            country="US",
            currency="USD",
        )


class MockFilings:
    """Stands in for SEC EDGAR Form 4."""

    # Simulated Form 4 insider filings for about one ticker in seven.
    async def get_form4(self, ticker: str, since: datetime) -> list[InsiderTransaction]:
        seed = _seed(ticker)
        if seed % 7 != 0:
            return []
        return [
            InsiderTransaction(
                ticker=ticker,
                insider_name="A. Director",
                is_purchase=True,
                value_usd=float(80_000 + seed % 400_000),
                filed_at=datetime.now(timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                - timedelta(hours=6),
            )
        ]

    # Mock mode produces no 8-K filings (see comment inside).
    async def get_8k(self, ticker: str, since: datetime) -> list[FilingEvent]:
        # Deliberately empty. Emitting mock 8-Ks would change catalyst and alert
        # counts across the existing suite; the real path is covered by the
        # SEC provider tests and by `catalyst_from_filing` unit tests instead.
        return []

    # No Form 4 details in mock mode (none are listed to describe).
    async def get_form4_details(self, filing: FilingEvent):
        # Mock mode lists no Form 4 filings, so there is nothing to describe;
        # transaction details are never invented.
        return None

    # Simulated periodic report filings (10-K / 10-Q).
    async def get_filings(
        self, ticker: str, since: datetime, forms: tuple[str, ...]
    ) -> list[FilingEvent]:
        # Periodic reports only; 8-K stays empty for the reason above. Not used
        # by the pipeline, so this cannot shift alert counts.
        candidates = [
            ("10-Q", "10-Q quarterly report (mock)", 20),
            ("10-K", "10-K annual report (mock)", 110),
        ]
        wanted = {f.upper() for f in forms}
        events = []
        for index, (form, summary, age_days) in enumerate(candidates):
            filed_at = _midnight_utc() - timedelta(days=age_days)
            if form not in wanted or filed_at < since:
                continue
            events.append(
                FilingEvent(
                    ticker=ticker,
                    form=form,
                    items=(),
                    summary=summary,
                    filed_at=filed_at,
                    accession_no=f"0000000000-00-{_seed(ticker) % 1000:03d}{index:03d}",
                    url=f"https://example.invalid/filings/{ticker.lower()}/{form}",
                )
            )
        return events


# Keyword tables for the offline materiality heuristic. Not a model -- just a
# transparent, deterministic stand-in so the pipeline runs with no keys.
_BULLISH_TERMS = (
    "raises",
    "raised",
    "beat",
    "buyback",
    "expanded",
    "record",
    "upgrade",
    "accelerating",
    "approval",
    "awarded",
)
_BEARISH_TERMS = (
    "withdraws",
    "cuts",
    "miss",
    "investigation",
    "recall",
    "downgrade",
    "resign",
    "delay",
    "impairment",
    "softening",
)
_MATERIAL_TERMS = (
    "guidance",
    "8-k",
    "material",
    "sec",
    "merger",
    "acquisition",
    "restate",
    "bankruptcy",
    "dividend",
    "full-year",
)


class MockMaterialityScorer:
    """Keyword heuristic standing in for FinBERT / an LLM call."""

    # Keyword heuristic: counts bullish and bearish phrases in the text to
    # estimate importance and direction. Used unless an AI scorer is configured.
    async def score(self, ticker: str, text: str) -> MaterialityScore:
        lowered = text.lower()
        bull = sum(term in lowered for term in _BULLISH_TERMS)
        bear = sum(term in lowered for term in _BEARISH_TERMS)
        material = sum(term in lowered for term in _MATERIAL_TERMS)

        direction = Direction.BEARISH if bear > bull else Direction.BULLISH
        # Saturating score so long documents cannot run away with it.
        raw = (material * 0.18) + (max(bull, bear) * 0.14)
        return MaterialityScore(
            score=round(min(raw, 1.0), 4),
            direction=direction,
            rationale=(
                f"heuristic: {material} materiality term(s), "
                f"{bull} bullish / {bear} bearish term(s)"
            ),
        )


class PaperExecutionService:
    """Paper-trading mock. Records intent; never reaches a broker.

    Execution is explicitly out of MVP scope. This exists so the interface is
    stable for phase 2, and so nothing in the codebase is tempted to grow a
    real order path by accident.
    """

    # Start with no orders.
    def __init__(self) -> None:
        self.submitted: list[OrderRequest] = []

    # Records the order in memory and pretends it was accepted. Nothing is
    # ever sent to a broker.
    async def submit(self, order: OrderRequest) -> OrderReceipt:
        self.submitted.append(order)
        return OrderReceipt(
            accepted=True,
            broker_order_id=f"paper-{len(self.submitted):06d}",
            detail="Paper trade recorded. No broker was contacted.",
            submitted_payload={
                "ticker": order.ticker,
                "side": order.side,
                "quantity": order.quantity,
            },
        )
