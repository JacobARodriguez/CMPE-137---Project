"""Pydantic request/response models -- the API's public contract.

The Flutter client's Dart models mirror these field-for-field. Changing a field
name here is a breaking change for the app.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.domain import (
    AlertStatus,
    CatalystType,
    Combinator,
    Direction,
    RuleType,
)
from app.rule_parameters import validate_parameters

# ----------------------------------------------------------------- auth ------


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    id: int
    email: str
    created_at: datetime


class PreferencesResponse(BaseModel):
    onboarding_completed: bool


class PreferencesUpdate(BaseModel):
    onboarding_completed: bool


# ------------------------------------------------------------ watchlist ------


class WatchlistItemCreate(BaseModel):
    ticker: str = Field(min_length=1, max_length=16)
    sector: str | None = Field(default=None, max_length=64)


class WatchlistItemResponse(BaseModel):
    id: int
    ticker: str
    sector: str | None
    created_at: datetime


# ------------------------------------------------------------ rule sets ------


class RuleSpecPayload(BaseModel):
    type: RuleType
    params: dict = Field(default_factory=dict)
    enabled: bool = True


class RuleSetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    combinator: Combinator = Combinator.OR
    rules: list[RuleSpecPayload] = Field(min_length=1)
    is_active: bool = True

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_rules(self):
        if not any(rule.enabled for rule in self.rules):
            raise ValueError("Enable at least one rule")
        for rule in self.rules:
            validate_parameters(rule.type, rule.params)
        return self


class RuleSetResponse(BaseModel):
    id: int
    name: str
    combinator: Combinator
    is_active: bool
    rules: list[RuleSpecPayload]
    created_at: datetime


# --------------------------------------------------------------- alerts ------


class CatalystResponse(BaseModel):
    ticker: str
    type: CatalystType
    source: str
    direction: Direction
    magnitude: float
    materiality: float | None
    headline: str
    detected_at: datetime
    window_expires_at: datetime


class AlertResponse(BaseModel):
    """One dashboard card."""

    id: int
    ticker: str
    direction: Direction
    confidence: float
    why: str
    catalyst_type: CatalystType
    rule_tags: list[str]
    status: AlertStatus
    created_at: datetime


class AlertFilters(BaseModel):
    """Dashboard filter state. Mirrors the Flutter filter bar."""

    tickers: list[str] | None = None
    catalyst_types: list[CatalystType] | None = None
    direction: Direction | None = None
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    confirmed_only: bool = True
    sort_by: str = Field(default="confidence", pattern="^(confidence|recency)$")
    limit: int = Field(default=100, ge=1, le=500)


# ------------------------------------------------------------- backtest ------


class BacktestRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=16)
    rule_set_id: int
    direction: Direction = Direction.BULLISH
    horizon_bars: int = Field(default=15, ge=1, le=200)
    bars: int = Field(default=200, ge=50, le=2000)


class BacktestSignalResponse(BaseModel):
    index: int
    bar_ts: str
    entry_price: float
    exit_price: float
    move_pct: float
    favorable: bool
    rule_tags: list[str]


class BacktestResponse(BaseModel):
    ticker: str
    direction: Direction
    horizon_bars: int
    bars_tested: int
    signal_count: int
    hit_rate: float
    average_move_pct: float
    signals: list[BacktestSignalResponse]


# --------------------------------------------------------------- system ------


class HealthResponse(BaseModel):
    status: str
    environment: str
    services: dict[str, str]
    window_store: str


# --------------------------------------------------------- market data ------
# Read-only views over the provider services. `provider` names the
# implementation that served the data ("alpaca", "finnhub", "sec_edgar" or
# "mock"), so mock data can never be mistaken for real.


class MarketSnapshotResponse(BaseModel):
    ticker: str
    provider: str
    price: float | None
    day_close: float | None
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


class BarResponse(BaseModel):
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


class BarsResponse(BaseModel):
    ticker: str
    provider: str
    # Historical bars end this many minutes before the request.
    delay_minutes: int
    bars: list[BarResponse]


class NewsItemResponse(BaseModel):
    ticker: str
    provider: str
    headline: str
    summary: str
    published_at: datetime
    url: str | None


class CompanyProfileResponse(BaseModel):
    ticker: str
    provider: str
    name: str
    exchange: str
    industry: str
    country: str
    currency: str
    ipo: str
    market_cap_millions: float | None
    shares_outstanding_millions: float | None
    website: str


class ScheduledEarningsResponse(BaseModel):
    ticker: str
    provider: str
    report_date: date
    hour: str
    period: str
    eps_estimate: float | None
    revenue_estimate: float | None


class FilingResponse(BaseModel):
    ticker: str
    company: str
    provider: str
    form: str
    items: list[str]
    summary: str
    filed_at: datetime
    report_date: str
    accession_no: str
    url: str | None


class SymbolMatchResponse(BaseModel):
    symbol: str
    name: str
    exchange: str
    provider: str


# -------------------------------------------------------------- outlook -----


class OutlookFactorResponse(BaseModel):
    name: str
    detail: str
    contribution: float
    kind: str


class OutlookWarningResponse(BaseModel):
    kind: str
    severity: str
    message: str


class TrackRecordResponse(BaseModel):
    direction: str
    samples: int
    # Share of similar past setups followed by a move in the signalled
    # direction (down for bearish). Not a forecast probability.
    hit_rate: float | None
    base_rate: float | None
    # hit_rate - base_rate; negative means the signal did worse than a typical
    # day. The app shows a caution icon when this is clearly negative.
    edge: float | None
    summary: str
    effective_samples: float
    reliability: str


class HorizonOutlookResponse(BaseModel):
    key: str
    label: str
    days: int
    direction: str
    score: int
    strength: str
    summary: str
    factors: list[OutlookFactorResponse]
    track_record: TrackRecordResponse | None
    definition: str
    technical_direction: str
    signal_strength: int
    reliability: str
    reliability_label: str
    assessment: str
    assessment_label: str
    warnings: list[OutlookWarningResponse]


class OutlookHeadlineResponse(BaseModel):
    headline: str
    published_at: datetime
    url: str | None
    provider: str
    tone: str


class OutlookEarningsResponse(BaseModel):
    report_date: date
    hour: str
    period: str
    eps_estimate: float | None


class LatestAlertResponse(BaseModel):
    direction: str
    confidence: float
    why: str
    catalyst_type: str
    created_at: datetime


class TickerOutlookResponse(BaseModel):
    ticker: str
    name: str
    as_of: datetime | None
    session_date: date | None
    market_open: bool
    price: float | None
    change_pct: float | None
    horizons: list[HorizonOutlookResponse]
    headlines: list[OutlookHeadlineResponse]
    upcoming_earnings: OutlookEarningsResponse | None
    notes: list[str]
    disclaimer: str
    # Most recent confirmed alert for this ticker in the last 7 days, if any.
    latest_alert: LatestAlertResponse | None
    # Which implementation served each data source ("mock" vs a real provider).
    providers: dict[str, str]
    warnings: list[OutlookWarningResponse]
    sparkline: list[float]
    relative_volume: float | None
    # Plain description of the price data, e.g. "15-min delayed (IEX)".
    price_label: str
    industry: str


# ------------------------------------------------------- market session -----


class SessionSegmentResponse(BaseModel):
    start: datetime
    end: datetime
    state: str


class OffsetSpanResponse(BaseModel):
    start: datetime
    offset_seconds: int
    abbreviation: str


class TradingDayResponse(BaseModel):
    date: date
    open: datetime
    close: datetime
    extended_open: datetime
    extended_close: datetime
    early_close: bool


class ClosureResponse(BaseModel):
    date: date
    name: str


class MarketSessionResponse(BaseModel):
    """Exchange status for the US equity market (America/New_York).

    Independent of data-provider health: the market can be open while a
    provider is down, and closed while historical data is fine. The client
    ticks through `segments` and `offsets` locally, so the clock needs no
    further requests until `valid_until`.
    """

    server_time: datetime
    timezone: str
    market: str
    state: str
    closed_reason: str | None
    holiday_name: str | None
    early_close_today: bool
    last_completed_session: date | None
    next_open: datetime | None
    next_close: datetime | None
    segments: list[SessionSegmentResponse]
    offsets: list[OffsetSpanResponse]
    trading_days: list[TradingDayResponse]
    closures: list[ClosureResponse]
    valid_until: datetime
    # "alpaca" (exchange calendar API) or "rules" (published NYSE rules; cannot
    # know about unscheduled closures).
    source: str


class MarketIndicatorResponse(BaseModel):
    """One market-overview card. `proxy` names the ETF actually measured when
    the index itself is not available from the configured provider."""

    key: str
    name: str
    symbol: str
    proxy: str | None
    value: float | None
    change_pct: float | None
    # "today so far" | "last session" | "unavailable"
    basis: str
    as_of: datetime | None
    data_label: str
    provider: str


# ------------------------------------------------------------ dashboard -----


class AttentionItemResponse(BaseModel):
    id: str
    kind: str
    severity: int
    ticker: str
    title: str
    detail: str
    at: datetime | None
    link_kind: str
    url: str | None


class DashboardSummaryResponse(BaseModel):
    generated_at: datetime
    market_open: bool
    briefing: list[str]
    attention: list[AttentionItemResponse]
    overview: list[MarketIndicatorResponse]


# -------------------------------------------------------- news & filings ----


class NewsArticleResponse(BaseModel):
    id: str
    headline: str
    tickers: list[str]
    company: str
    published_at: datetime
    source: str
    provider: str
    # Tone of the wording only, not market impact. "uncertain" = mixed cues.
    sentiment: str
    # How clearly the article is about the company: high (headline names it),
    # medium (summary names it), market (general market news).
    relevance: str
    summary: str
    url: str | None
    similar_count: int
    similar_sources: list[str]


class NewsFeedResponse(BaseModel):
    scope: str
    generated_at: datetime
    articles: list[NewsArticleResponse]
    sources: list[str]
    note: str


class InsiderTradeResponse(BaseModel):
    code: str
    kind: str
    label: str
    shares: float | None
    price: float | None
    value_usd: float | None
    acquired: bool | None
    derivative: bool


class InsiderDetailResponse(BaseModel):
    owner: str
    role: str
    trades: list[InsiderTradeResponse]
    summary: str


class FilingFeedItemResponse(BaseModel):
    ticker: str
    company: str
    form: str
    filed_at: datetime
    report_date: str
    accession_no: str
    # What this kind of filing is, in plain words.
    description: str
    # What this particular filing says (item codes, period, ...).
    summary: str
    insider: InsiderDetailResponse | None
    url: str | None


class FilingFeedResponse(BaseModel):
    generated_at: datetime
    filings: list[FilingFeedItemResponse]
    note: str


# ------------------------------------------------------------- discover -----


class DiscoverHorizonResponse(BaseModel):
    key: str
    direction: str
    score: int
    signal_strength: int
    reliability: str
    assessment: str


class DiscoverRowResponse(BaseModel):
    ticker: str
    name: str
    price: float | None
    change_pct: float | None
    relative_volume: float | None
    horizons: list[DiscoverHorizonResponse]
    news_count: int
    top_headline: str | None
    warnings: int
    as_of: datetime | None


class DiscoverResponse(BaseModel):
    universe_label: str
    universe: list[str]
    scanned_at: datetime | None
    scanning: bool
    refresh_minutes: int
    rows: list[DiscoverRowResponse]
    failed: list[str]
    note: str
