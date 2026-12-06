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


# Body of POST /auth/register. Passwords must be 8-128 characters.
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


# Body of POST /auth/login.
class LoginRequest(BaseModel):
    email: EmailStr
    password: str


# Returned after login/register: the JWT the app sends on later requests.
class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


# The signed-in user (GET /auth/me).
class UserResponse(BaseModel):
    id: int
    email: str
    created_at: datetime


# Per-user settings; currently whether onboarding was completed.
class PreferencesResponse(BaseModel):
    onboarding_completed: bool


# Body of PUT /auth/me/preferences.
class PreferencesUpdate(BaseModel):
    onboarding_completed: bool


# ------------------------------------------------------------ watchlist ------


# Body of POST /watchlist: the ticker to add.
class WatchlistItemCreate(BaseModel):
    ticker: str = Field(min_length=1, max_length=16)
    sector: str | None = Field(default=None, max_length=64)


# One watchlist entry as returned to the app.
class WatchlistItemResponse(BaseModel):
    id: int
    ticker: str
    sector: str | None
    created_at: datetime


# ------------------------------------------------------------ rule sets ------


# One rule inside a rule set: its type, parameters and on/off switch.
class RuleSpecPayload(BaseModel):
    type: RuleType
    params: dict = Field(default_factory=dict)
    enabled: bool = True


class RuleSetUpdate(BaseModel):
    """Full replacement of a saved profile's name, combinator and rules.

    Activation is deliberately not part of an edit: it goes through
    /activate so a user can never edit their way to having no active profile.
    """

    name: str = Field(min_length=1, max_length=80)
    combinator: Combinator = Combinator.OR
    rules: list[RuleSpecPayload] = Field(min_length=1)

    # Strip surrounding spaces so "  My rules " is stored as "My rules".
    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    # At least one rule must be enabled, and every rule's parameters must be
    # valid (positive numbers, fast EMA below slow EMA ...).
    @model_validator(mode="after")
    def validate_rules(self):
        if not any(rule.enabled for rule in self.rules):
            raise ValueError("Enable at least one rule")
        for rule in self.rules:
            validate_parameters(rule.type, rule.params)
        return self


# Body of POST /rule-sets: like an update, plus whether to activate it.
class RuleSetCreate(RuleSetUpdate):
    is_active: bool = True


# A saved rule set as returned to the app.
class RuleSetResponse(BaseModel):
    id: int
    name: str
    combinator: Combinator
    is_active: bool
    rules: list[RuleSpecPayload]
    created_at: datetime


# --------------------------------------------------------------- alerts ------


# The event that started an alert (news, filing, earnings ...).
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


# Body of POST /backtest: which ticker, rule set and direction to replay,
# how many bars to use, and how many bars ahead to measure each move.
class BacktestRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=16)
    rule_set_id: int
    direction: Direction = Direction.BULLISH
    horizon_bars: int = Field(default=15, ge=1, le=200)
    bars: int = Field(default=200, ge=50, le=2000)


# One historical firing of the rule set and how the price moved after it.
class BacktestSignalResponse(BaseModel):
    index: int
    bar_ts: str
    entry_price: float
    exit_price: float
    move_pct: float
    favorable: bool
    rule_tags: list[str]


# Backtest summary (signal count, hit rate, average move) plus every signal.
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


# GET /health: server status and which provider is live for each service.
class HealthResponse(BaseModel):
    status: str
    environment: str
    services: dict[str, str]
    window_store: str


# --------------------------------------------------------- market data ------
# Read-only views over the provider services. `provider` names the
# implementation that served the data ("alpaca", "finnhub", "sec_edgar" or
# "mock"), so mock data can never be mistaken for real.


# Latest price/quote and daily bar for one ticker.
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


# One OHLCV price bar (open, high, low, close, volume).
class BarResponse(BaseModel):
    ts: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


# A series of price bars plus how delayed the feed is.
class BarsResponse(BaseModel):
    ticker: str
    provider: str
    # Historical bars end this many minutes before the request.
    delay_minutes: int
    bars: list[BarResponse]


# One raw news headline from a provider.
class NewsItemResponse(BaseModel):
    ticker: str
    provider: str
    headline: str
    summary: str
    published_at: datetime
    url: str | None


# Basic company facts (name, industry, market cap ...).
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


# An upcoming earnings date with analysts' estimates.
class ScheduledEarningsResponse(BaseModel):
    ticker: str
    provider: str
    report_date: date
    hour: str
    period: str
    eps_estimate: float | None
    revenue_estimate: float | None


# One SEC filing for a single ticker.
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


# One ticker-search suggestion.
class SymbolMatchResponse(BaseModel):
    symbol: str
    name: str
    exchange: str
    provider: str


# -------------------------------------------------------------- outlook -----


# One factor behind an outlook score and its contribution in points.
class OutlookFactorResponse(BaseModel):
    name: str
    detail: str
    contribution: float
    kind: str


# A contradiction or risk attached to an outlook.
class OutlookWarningResponse(BaseModel):
    kind: str
    severity: str
    message: str


# Historical hit rate of similar chart setups vs a typical day.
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


# The outlook for one horizon (next day, week or month).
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


# A headline used by the outlook, with its tone.
class OutlookHeadlineResponse(BaseModel):
    headline: str
    published_at: datetime
    url: str | None
    provider: str
    tone: str


# The next earnings date shown on the analysis page.
class OutlookEarningsResponse(BaseModel):
    report_date: date
    hour: str
    period: str
    eps_estimate: float | None


# The most recent confirmed alert for a ticker.
class LatestAlertResponse(BaseModel):
    direction: str
    confidence: float
    why: str
    catalyst_type: str
    created_at: datetime


# GET /outlook/{ticker}: everything the dashboard card and analysis page
# show for one stock.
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


# A period with a single market state (pre-market, regular, closed ...).
class SessionSegmentResponse(BaseModel):
    start: datetime
    end: datetime
    state: str


# New York's UTC offset from a given instant (handles daylight saving).
class OffsetSpanResponse(BaseModel):
    start: datetime
    offset_seconds: int
    abbreviation: str


# One trading day's open and close times.
class TradingDayResponse(BaseModel):
    date: date
    open: datetime
    close: datetime
    extended_open: datetime
    extended_close: datetime
    early_close: bool


# A day the exchange is closed (holiday or special closure).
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


# One "Needs attention" item on the dashboard.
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


# GET /dashboard/summary: overview tiles, briefing and attention items.
class DashboardSummaryResponse(BaseModel):
    generated_at: datetime
    market_open: bool
    briefing: list[str]
    attention: list[AttentionItemResponse]
    overview: list[MarketIndicatorResponse]


# -------------------------------------------------------- news & filings ----


# One article on the News page (after duplicate merging and tagging).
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


# GET /news: the article list and the providers that supplied it.
class NewsFeedResponse(BaseModel):
    scope: str
    generated_at: datetime
    articles: list[NewsArticleResponse]
    sources: list[str]
    note: str


# One transaction reported in a Form 4 insider filing.
class InsiderTradeResponse(BaseModel):
    code: str
    kind: str
    label: str
    shares: float | None
    price: float | None
    value_usd: float | None
    acquired: bool | None
    derivative: bool


# The insider behind a Form 4 and their trades.
class InsiderDetailResponse(BaseModel):
    owner: str
    role: str
    trades: list[InsiderTradeResponse]
    summary: str


# One filing on the News & Filings page, with a plain description.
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


# GET /filings: filings for the watchlist.
class FilingFeedResponse(BaseModel):
    generated_at: datetime
    filings: list[FilingFeedItemResponse]
    note: str


# ------------------------------------------------------------- discover -----


# A quick-scan reading for one horizon on the Discover page.
class DiscoverHorizonResponse(BaseModel):
    key: str
    direction: str
    score: int
    signal_strength: int
    reliability: str
    assessment: str


# One scanned stock on the Discover page.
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


# GET /discover: the scanned universe, scan status and results.
class DiscoverResponse(BaseModel):
    universe_label: str
    universe: list[str]
    scanned_at: datetime | None
    scanning: bool
    refresh_minutes: int
    rows: list[DiscoverRowResponse]
    failed: list[str]
    note: str
