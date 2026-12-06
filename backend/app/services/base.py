"""Service interfaces for every external data provider.

Rules of the road for this package:

1. NOTHING outside `app.services` may talk to an external API. The pipeline and
   the API layer depend only on these Protocols.
2. Every provider ships a mock implementation so the whole pipeline runs offline
   with no keys set.
3. Real implementations are selected in `app.services.registry` based on which
   credentials are configured.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol, runtime_checkable

from app.domain import Bar, Direction
from app.services.exchange_calendar import TradingDay

# Exchange symbols: letters/digits plus a class separator ("BRK.B", "BF-B").
# Anything else is rejected before it can be interpolated into a provider URL.
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9]{0,6}(?:[.\-][A-Z0-9]{1,3})?$")


def normalize_ticker(raw: str) -> str | None:
    """Upper-cased ticker, or None if it cannot be a real exchange symbol."""
    ticker = (raw or "").strip().upper()
    return ticker if _TICKER_RE.fullmatch(ticker) else None


class ServiceNotWired(RuntimeError):
    """Raised by a real provider that has not been implemented yet.

    The scaffold ships mocks for every provider; real clients land in the
    "real API wiring" milestone. Raising loudly beats silently returning
    empty data and making the pipeline look broken.
    """


class ProviderError(RuntimeError):
    """A provider call failed in a way the caller should degrade around."""

    # Remember which provider failed and the HTTP status, for /health.
    def __init__(self, provider: str, message: str, status: int | None = None):
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.status = status


class ProviderPremiumError(ProviderError):
    """The credential is valid but not entitled to this endpoint (401/403)."""


# One news headline for a ticker, as any news provider returns it.
@dataclass(frozen=True, slots=True)
class NewsItem:
    ticker: str
    headline: str
    body: str
    published_at: datetime
    url: str | None = None
    # Original publisher (e.g. "Reuters", "benzinga"), when the provider says.
    source: str = ""


# One unusual options trade (large bet on the price going up or down).
@dataclass(frozen=True, slots=True)
class OptionsFlowEvent:
    ticker: str
    premium_usd: float
    direction: Direction
    contract: str
    observed_at: datetime


# An insider trade from an SEC Form 4: who, buy or sell, shares and price.
@dataclass(frozen=True, slots=True)
class InsiderTransaction:
    ticker: str
    insider_name: str
    is_purchase: bool
    value_usd: float
    filed_at: datetime
    # SEC's canonical filing identifier. Defaulted so positional construction
    # keeps working, and picked up automatically by the `asdict()` in
    # `catalyst_from_insider`, which is what makes dedup survive a recomputed
    # `value_usd`. Empty for providers that have no equivalent.
    accession_no: str = ""


@dataclass(frozen=True, slots=True)
class FilingEvent:
    """An SEC filing index entry: 8-K events, 10-K/10-Q reports, Form 4s."""

    ticker: str
    form: str
    items: tuple[str, ...]
    summary: str
    filed_at: datetime
    accession_no: str
    url: str | None = None
    # Period the report covers (10-K/10-Q fiscal period end). Empty if SEC
    # gives none, which is normal for 8-Ks.
    report_date: str = ""
    # Company name as registered with the SEC.
    company: str = ""


@dataclass(frozen=True, slots=True)
class InsiderTrade:
    """One line of a Form 4, described by what it actually is."""

    code: str  # SEC transaction code (P, S, A, M, F, G, ...)
    # "open_market_purchase" | "open_market_sale" | "compensation" |
    # "exercise" | "tax_withholding" | "gift" | "other"
    kind: str
    label: str
    shares: float | None
    price: float | None
    acquired: bool | None  # True acquired, False disposed, None unknown
    derivative: bool = False

    # Dollar value of the trade (shares x price), if both are known.
    @property
    def value_usd(self) -> float | None:
        if self.shares is None or self.price is None:
            return None
        return self.shares * self.price


# Full detail of a Form 4 (owner, role and every transaction in it).
@dataclass(frozen=True, slots=True)
class Form4Detail:
    owner: str
    role: str
    trades: tuple[InsiderTrade, ...]
    summary: str


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    """Latest trade/quote plus today's and yesterday's daily bars.

    `realtime` and `delay_minutes` exist so no caller can mistake delayed or
    single-venue data for the consolidated real-time tape.
    """

    ticker: str
    price: float | None
    bid: float | None
    ask: float | None
    day_open: float | None
    day_high: float | None
    day_low: float | None
    day_volume: float | None
    prev_close: float | None
    as_of: datetime | None
    feed: str
    realtime: bool
    delay_minutes: int
    coverage: str
    # Close of the latest daily bar (the last completed or current session).
    day_close: float | None = None


@dataclass(frozen=True, slots=True)
class SymbolMatch:
    """A tradable symbol suggested for a typed query (ticker or company name)."""

    symbol: str
    name: str
    exchange: str


# Basic company facts used for names and industry grouping.
@dataclass(frozen=True, slots=True)
class CompanyProfile:
    ticker: str
    name: str
    exchange: str = ""
    industry: str = ""
    country: str = ""
    currency: str = ""
    ipo: str = ""
    market_cap_millions: float | None = None
    shares_outstanding_millions: float | None = None
    website: str = ""


@dataclass(frozen=True, slots=True)
class ScheduledEarnings:
    """A not-yet-reported earnings release: a known future catalyst date."""

    ticker: str
    report_date: date
    hour: str  # "bmo" | "amc" | "dmh" | "" (unknown)
    period: str
    eps_estimate: float | None = None
    revenue_estimate: float | None = None


# A reported quarter: actual vs estimated earnings per share.
@dataclass(frozen=True, slots=True)
class EarningsSurprise:
    ticker: str
    period: str
    eps_actual: float
    eps_estimate: float
    reported_at: datetime

    # How far actual EPS beat (+) or missed (-) the estimate, in percent.
    @property
    def surprise_pct(self) -> float:
        if self.eps_estimate == 0:
            return 0.0
        return (self.eps_actual - self.eps_estimate) / abs(self.eps_estimate) * 100.0


@dataclass(frozen=True, slots=True)
class MaterialityScore:
    """0..1 materiality plus the direction the text implies."""

    score: float
    direction: Direction
    rationale: str = ""


# A paper-trading order (never sent to a real broker).
@dataclass(frozen=True, slots=True)
class OrderRequest:
    ticker: str
    side: str  # "buy" | "sell"
    quantity: float
    client_tag: str = ""


# What the (mock) broker returns for an order.
@dataclass(frozen=True, slots=True)
class OrderReceipt:
    accepted: bool
    broker_order_id: str
    detail: str = ""
    submitted_payload: dict = field(default_factory=dict)


@runtime_checkable
class MarketDataService(Protocol):
    """Price/volume bars and company news (Alpaca in production).

    `limit` is a floor on history, not a hard cap. A real provider must return
    the whole of the most recent regular session so the opening-range rule
    measures the real 09:30 ET range, and a full session is routinely longer
    than the default `bar_lookback`. Callers that need an exact count (the
    backtest route) trim the tail themselves.
    """

    # Recent 1-minute bars, oldest first.
    async def get_bars(self, ticker: str, limit: int) -> list[Bar]: ...

    async def get_daily_bars(self, ticker: str, days: int) -> list[Bar]:
        """Up to `days` daily bars, oldest first, split/dividend adjusted."""
        ...

    # News for the ticker published since `since`.
    async def get_news(self, ticker: str, since: datetime) -> list[NewsItem]: ...

    # Latest trade/quote and daily bar, or None if unavailable.
    async def get_snapshot(self, ticker: str) -> MarketSnapshot | None: ...

    # Ticker autocomplete by symbol prefix or company name.
    async def search_symbols(self, query: str, limit: int) -> list[SymbolMatch]: ...

    async def get_trading_calendar(
        self, start: date, end: date
    ) -> tuple[list[TradingDay], str]:
        """Exchange trading days in [start, end] and the source used
        ("alpaca" or "rules")."""
        ...


@runtime_checkable
class OptionsFlowService(Protocol):
    """Unusual options activity and insider filings (Unusual Whales)."""

    # Unusual options activity since `since`.
    async def get_unusual_flow(
        self, ticker: str, since: datetime
    ) -> list[OptionsFlowEvent]: ...

    # Insider transactions since `since`.
    async def get_insider_transactions(
        self, ticker: str, since: datetime
    ) -> list[InsiderTransaction]: ...


@runtime_checkable
class FundamentalsService(Protocol):
    """Earnings, company news and profile (Finnhub).

    Only `get_earnings_surprises` feeds the alert pipeline. Company news is
    deliberately NOT a catalyst source: the same wire story arrives through
    Alpaca news too, and two providers' copies would alert twice.
    """

    # Reported earnings (with the surprise) since `since`.
    async def get_earnings_surprises(
        self, ticker: str, since: datetime
    ) -> list[EarningsSurprise]: ...

    # Earnings reports scheduled within the next `days_ahead` days.
    async def get_upcoming_earnings(
        self, ticker: str, days_ahead: int
    ) -> list[ScheduledEarnings]: ...

    # Company-specific news since `since`.
    async def get_company_news(
        self, ticker: str, since: datetime
    ) -> list[NewsItem]: ...

    # Company profile, or None for an unknown ticker.
    async def get_company_profile(self, ticker: str) -> CompanyProfile | None: ...

    async def get_market_news(self, limit: int) -> list[NewsItem]:
        """General market headlines (not tied to one company)."""
        ...


@runtime_checkable
class FilingsService(Protocol):
    """Free SEC EDGAR source: Form 4, 8-K, 10-K and 10-Q."""

    # Form 4 insider trades filed since `since`.
    async def get_form4(
        self, ticker: str, since: datetime
    ) -> list[InsiderTransaction]: ...

    # 8-K major-event filings since `since`.
    async def get_8k(self, ticker: str, since: datetime) -> list[FilingEvent]: ...

    # Filings of the given form types since `since`, newest first.
    async def get_filings(
        self, ticker: str, since: datetime, forms: tuple[str, ...]
    ) -> list[FilingEvent]: ...

    async def get_form4_details(self, filing: FilingEvent) -> Form4Detail | None:
        """What a Form 4 actually reports. None if the document is unavailable."""
        ...


@runtime_checkable
class MaterialityScorer(Protocol):
    """Scores TEXT catalysts only (8-K, press release, transcript).

    Numeric catalysts -- EPS surprise %, insider $ value, options premium --
    never reach this interface; they carry their own magnitude.
    """

    # Rates how important a piece of text is for the stock (0..1).
    async def score(self, ticker: str, text: str) -> MaterialityScore: ...


@runtime_checkable
class ExecutionService(Protocol):
    """Phase-2 placeholder. Paper-trading mock only.

    Deliberately NOT wired to a live broker. Confluence does not place
    discretionary trades; any future execution must be user-preconfigured rules
    routed through a licensed broker.
    """

    # Records a paper order and returns a receipt.
    async def submit(self, order: OrderRequest) -> OrderReceipt: ...
