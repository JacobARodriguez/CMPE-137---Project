"""Per-ticker outlook: a transparent Bullish / Bearish / Neutral read for the
next day, week and month.

This is deliberately NOT a black box. Every horizon's score is the weighted sum
of named factors, each with a plain-English explanation, and the factor
contributions add up to the score shown. Alongside it sits a track record: how
often this ticker's price actually moved in the predicted direction after past
chart setups like today's. That number is computed only from data available on
each historical day, so it cannot peek at the future.

Two kinds of factor:

* chart factors -- computed from daily bars alone, so they can be re-run on
  every historical day. These drive the track record.
* context factors -- news tone, recent earnings, insider trades, and where the
  last session closed against its average traded price. Only today's values
  are available, so they move the score but are not part of the track record.

Unlike alerts, an outlook needs no catalyst: every watched ticker gets one,
including when the market is closed (it then reads the last completed session).

The output is an educated estimate, not a forecast anyone can promise. The API
and the app both say so.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone

from app.domain import Bar
from app.services.base import (
    EarningsSurprise,
    InsiderTransaction,
    NewsItem,
    ScheduledEarnings,
)
from app.services.exchange_calendar import load_session
from app.services.market_calendar import (
    et_utc_offset_hours,
    rth_close_utc,
    session_open_utc,
)

logger = logging.getLogger(__name__)

# (key, label, trading days ahead)
HORIZONS: tuple[tuple[str, str, int], ...] = (
    ("day", "Next day", 1),
    ("week", "Next week", 5),
    ("month", "Next month", 21),
)

# Scores run -100..100. Inside this band the evidence is too mixed to call.
NEUTRAL_BAND = 15
MODERATE_FROM = 35
STRONG_FROM = 60
# Fewer similar past setups than this and a hit rate means little.
MIN_TRACK_SAMPLES = 20
# History requested from the provider: three trading years. The 200-day average
# needs 200, and a monthly track record needs many non-overlapping months to
# say anything (see `classify_reliability`).
DAILY_HISTORY = 756
NEWS_LOOKBACK_DAYS = 7
EARNINGS_LOOKBACK_DAYS = 7
INSIDER_LOOKBACK_DAYS = 90
UPCOMING_EARNINGS_DAYS = 35
MAX_HEADLINES = 6
# First index each horizon's chart factors are fully defined (20-day volume and
# average; 50-day average). Earlier days would be scored on fewer factors and
# are not comparable "similar setups".
_TRACK_WARMUP = {"day": 20, "week": 20, "month": 50}

HORIZON_DEFINITIONS = {
    "day": "Next trading session",
    "week": "Next 5 trading sessions",
    "month": "Next 21 trading sessions (about one month)",
}

RELIABILITY_LABELS = {
    "strong": "Strong historical support",
    "moderate": "Moderate historical support",
    "weak": "Weak historical support",
    "conflicting": "Conflicting historical evidence",
    "insufficient": "Insufficient historical data",
    "untested": "No chart signal to test",
}
ASSESSMENT_LABELS = {
    "supported": "Supported by history",
    "unconfirmed": "Unconfirmed signal",
    "conflicting": "Conflicting evidence",
    "mixed": "Mixed signals",
    "insufficient": "Insufficient data",
}
# Fewer roughly independent outcomes than this and no reliability verdict is
# given at all.
MIN_EFFECTIVE_SAMPLES = 10

DISCLAIMER = (
    "Educational estimate based on recent price action, news and filings. "
    "Not financial advice; markets can move against any signal."
)


# --------------------------------------------------------------- results ---


# One named reason behind a horizon score, e.g. "20-day trend: price is 3%
# above its 20-day average", and how many points it contributed.
@dataclass(frozen=True, slots=True)
class Factor:
    name: str
    detail: str
    # Points this factor adds to (or takes from) the horizon score. The
    # contributions of a horizon's factors sum to its score.
    contribution: float
    kind: str  # "chart" | "news" | "earnings" | "insider"


@dataclass(frozen=True, slots=True)
class Warning:
    """Something a reader must see next to the forecast, not in a tooltip."""

    kind: str
    severity: str  # "warning" (contradiction) | "caution" (risk) | "info"
    message: str


# Result of replaying this stock's history: when today's chart signal
# appeared before, how often did the price move the predicted way, compared
# with how often it moved that way on any day (the "base rate")?
@dataclass(frozen=True, slots=True)
class TrackRecord:
    direction: str  # what the chart signal pointed to: "bullish" | "bearish"
    samples: int
    # Moved in the signalled direction (up for bullish, down for bearish).
    # None when there are too few samples to quote a rate.
    hit_rate: float | None
    base_rate: float | None  # how often price moved that way on ANY day
    # hit_rate - base_rate: positive means the signal beat a typical day.
    edge: float | None
    summary: str
    # Samples adjusted for overlapping outcome windows (see classify_reliability).
    effective_samples: float = 0.0
    reliability: str = "insufficient"


# The complete read for one horizon (day, week or month): score, direction,
# strength, factors, warnings, track record and overall assessment.
@dataclass(frozen=True, slots=True)
class HorizonOutlook:
    key: str
    label: str
    days: int
    direction: str  # "bullish" | "bearish" | "neutral"
    # Weighted evidence, -100..100. NOT a probability: +84 does not mean an
    # 84% chance of a rise. Historical reliability is reported separately.
    score: int
    strength: str  # "slight" | "moderate" | "strong" | "mixed"
    summary: str
    factors: list[Factor]
    track_record: TrackRecord | None
    definition: str = ""
    # The chart-only read, which is what the track record tests.
    technical_direction: str = "neutral"
    signal_strength: int = 0  # 0..100, |chart-only score|
    reliability: str = "untested"
    reliability_label: str = ""
    assessment: str = "mixed"
    assessment_label: str = ""
    warnings: list[Warning] = field(default_factory=list)


# A recent headline with its tone, shown on the analysis page.
@dataclass(frozen=True, slots=True)
class Headline:
    headline: str
    published_at: datetime
    url: str | None
    provider: str
    tone: str  # "positive" | "negative" | "neutral"


# Everything computed for one stock: price data plus the three horizons.
# This is what GET /outlook/{ticker} returns.
@dataclass(frozen=True, slots=True)
class TickerOutlook:
    ticker: str
    name: str
    as_of: datetime | None
    session_date: date | None
    market_open: bool
    price: float | None
    change_pct: float | None
    horizons: list[HorizonOutlook]
    headlines: list[Headline]
    upcoming_earnings: ScheduledEarnings | None
    notes: list[str]
    disclaimer: str = DISCLAIMER
    # Ticker-level warnings, e.g. short- and long-term horizons disagreeing.
    warnings: list[Warning] = field(default_factory=list)
    # Recent daily closes for a sparkline, oldest first.
    sparkline: list[float] = field(default_factory=list)
    # Latest session volume / prior 20-session average. Partial while open.
    relative_volume: float | None = None
    industry: str = ""


# All the raw data one outlook needs, gathered before any scoring happens
# (daily and intraday bars, news, earnings, insider trades ...).
@dataclass(slots=True)
class OutlookInputs:
    ticker: str
    now: datetime
    daily: list[Bar] = field(default_factory=list)
    intraday: list[Bar] = field(default_factory=list)
    news: list[tuple[NewsItem, str]] = field(default_factory=list)
    earnings: list[EarningsSurprise] = field(default_factory=list)
    upcoming: list[ScheduledEarnings] = field(default_factory=list)
    insiders: list[InsiderTransaction] = field(default_factory=list)
    name: str = ""
    notes: list[str] = field(default_factory=list)
    # From the exchange calendar (holiday-aware). None falls back to the
    # weekday/hours check in `is_market_open`.
    market_open: bool | None = None
    industry: str = ""


# ------------------------------------------------------------ indicators ---


# Keeps a value inside [low, high] (default -1..1); NaN becomes 0.
# Every factor's raw reading is squashed into -1..1 this way.
def _clamp(value: float, low: float = -1.0, high: float = 1.0) -> float:
    if math.isnan(value):
        return 0.0
    return max(low, min(high, value))


def ema_series(values: list[float], period: int) -> list[float | None]:
    """Causal EMA: entry i uses values[:i+1] only. None until `period` values."""
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    alpha = 2.0 / (period + 1)
    current = sum(values[:period]) / period  # seed with the simple average
    out[period - 1] = current
    for i in range(period, len(values)):
        current = alpha * values[i] + (1 - alpha) * current
        out[i] = current
    return out


def rsi_series(values: list[float], period: int = 14) -> list[float | None]:
    """Causal Wilder RSI. None until `period + 1` values."""
    out: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        change = values[i] - values[i - 1]
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    avg_gain, avg_loss = gains / period, losses / period

    # RSI from the current average gain and loss: 100 - 100 / (1 + gain/loss).
    def value() -> float:
        if avg_loss == 0:
            return 100.0 if avg_gain > 0 else 50.0
        return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)

    out[period] = value()
    for i in range(period + 1, len(values)):
        change = values[i] - values[i - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0.0)) / period
        out[i] = value()
    return out


@dataclass(slots=True)
class _Series:
    """Daily bars plus their indicator series, aligned by index."""

    bars: list[Bar]
    close: list[float]
    ema5: list[float | None]
    ema10: list[float | None]
    ema20: list[float | None]
    ema50: list[float | None]
    ema200: list[float | None]
    rsi14: list[float | None]

    # Precomputes closing prices, moving averages and RSI for a bar series once,
    # so the factors (and the historical replay) can read them by index.
    @classmethod
    def of(cls, bars: list[Bar]) -> _Series:
        close = [b.close for b in bars]
        return cls(
            bars=bars,
            close=close,
            ema5=ema_series(close, 5),
            ema10=ema_series(close, 10),
            ema20=ema_series(close, 20),
            ema50=ema_series(close, 50),
            ema200=ema_series(close, 200),
            rsi14=rsi_series(close, 14),
        )


# Formats a fraction as a percentage without its sign, e.g. -0.031 -> "3.1%".
def _pct(value: float) -> str:
    return f"{abs(value) * 100:.1f}%"


# --------------------------------------------------------- chart factors ---
# Each returns (name, impact in -1..1, weight, plain-English detail) or None
# when the data needed is not there yet. They read only index <= i.

_Raw = tuple[str, float, float, str]


# DAY factor: yesterday's move. A 2% rise scores +1, a 2% fall -1,
# smaller moves proportionally (1% -> +0.5). Weight 1.0.
def _last_session(s: _Series, i: int) -> _Raw | None:
    if i < 1 or s.close[i - 1] <= 0:
        return None
    move = s.close[i] / s.close[i - 1] - 1
    word = "up" if move >= 0 else "down"
    return (
        "Last session",
        _clamp(move / 0.02),
        1.0,
        f"Closed {word} {_pct(move)} in its most recent session.",
    )


# DAY factor: where the close sat within the day's high-low range. At the
# high -> +1 (buyers won), at the low -> -1 (sellers won). Weight 0.5.
def _close_in_range(s: _Series, i: int) -> _Raw | None:
    bar = s.bars[i]
    span = bar.high - bar.low
    if span <= 0:
        return None
    location = (bar.close - bar.low) / span
    if location >= 0.7:
        detail = "Closed near the day's high: buyers were in control at the end."
    elif location <= 0.3:
        detail = "Closed near the day's low: sellers were in control at the end."
    else:
        detail = "Closed in the middle of the day's range: no clear winner."
    return ("Finish of the day", _clamp(2 * location - 1), 0.5, detail)


# DAY factor: volume vs the 20-day average. Only counts when volume is at
# least 1.2x normal, and then in the direction the price moved (heavy
# buying is bullish, heavy selling bearish). Weight 0.5.
def _volume(s: _Series, i: int) -> _Raw | None:
    if i < 20:
        return None
    window = [b.volume for b in s.bars[i - 20 : i]]
    average = sum(window) / len(window)
    if average <= 0 or s.close[i - 1] <= 0:
        return None
    ratio = s.bars[i].volume / average
    move = s.close[i] / s.close[i - 1] - 1
    if ratio >= 1.2:
        direction = "rise" if move >= 0 else "drop"
        return (
            "Trading volume",
            _clamp(math.copysign(min(ratio - 1, 1.0), move)),
            0.5,
            f"Volume was {ratio:.1f}x its 20-day average, which backs up "
            f"the {direction}.",
        )
    return (
        "Trading volume",
        0.0,
        0.5,
        f"Volume was {ratio:.1f}x its 20-day average: no unusual interest.",
    )


# Price vs a moving average (5-day for DAY, 20-day for WEEK, 50-day for
# MONTH). Above the average is bullish; `scale` is the gap that counts as a
# full +1/-1 (e.g. 4% for the 20-day).
def _vs_average(
    s: _Series, i: int, ema: list[float | None], days: int, scale: float, w: float
) -> _Raw | None:
    level = ema[i]
    if level is None or level <= 0:
        return None
    gap = s.close[i] / level - 1
    side = "above" if gap >= 0 else "below"
    trend = "uptrend" if gap >= 0 else "downtrend"
    return (
        f"{days}-day trend",
        _clamp(gap / scale),
        w,
        f"Price is {_pct(gap)} {side} its {days}-day average ({trend}).",
    )


# Fast vs slow moving average (10 vs 20-day for WEEK, 50 vs 200-day for
# MONTH). Fast above slow means an uptrend is building. Weight 1.0.
def _average_cross(
    s: _Series,
    i: int,
    fast: list[float | None],
    slow: list[float | None],
    names: tuple[int, int],
    scale: float,
    meaning: tuple[str, str],
) -> _Raw | None:
    a, b = fast[i], slow[i]
    if a is None or b is None or b <= 0:
        return None
    gap = a / b - 1
    side = "above" if gap >= 0 else "below"
    return (
        f"{names[0]} vs {names[1]}-day average",
        _clamp(gap / scale),
        1.0,
        f"The {names[0]}-day average is {side} the {names[1]}-day average "
        f"({meaning[0] if gap >= 0 else meaning[1]}).",
    )


# Momentum: % change over the last `days` sessions (5 for WEEK, 20 for
# MONTH), scaled so a `scale`-sized move scores +1/-1. Weight 1.0.
def _momentum(s: _Series, i: int, days: int, scale: float) -> _Raw | None:
    if i < days or s.close[i - days] <= 0:
        return None
    move = s.close[i] / s.close[i - days] - 1
    word = "Up" if move >= 0 else "Down"
    return (
        f"{days}-session momentum",
        _clamp(move / scale),
        1.0,
        f"{word} {_pct(move)} over the past {days} sessions.",
    )


# WEEK factor: RSI "stretched" check. RSI >= 70 (rose very fast) leans
# bearish because pullbacks are common; RSI <= 30 leans bullish (bounce).
# Otherwise 0. Weight 0.75.
def _stretched(s: _Series, i: int) -> _Raw | None:
    value = s.rsi14[i]
    if value is None:
        return None
    if value >= 70:
        return (
            "Stretched?",
            -0.6,
            0.75,
            f"It has risen fast (RSI {value:.0f} of 100), so a pause or "
            "pullback is common from here.",
        )
    if value <= 30:
        return (
            "Stretched?",
            0.6,
            0.75,
            f"It has fallen fast (RSI {value:.0f} of 100), so a bounce is "
            "common from here.",
        )
    return (
        "Stretched?",
        0.0,
        0.75,
        f"Not overbought or oversold (RSI {value:.0f} of 100).",
    )


# Picks the chart factors for a horizon, evaluated at bar index `i`.
# Using an index (not "today") is what lets the track record re-run the
# same factors on every past day without seeing later data.
def _chart_factors(s: _Series, i: int, horizon: str) -> list[_Raw]:
    if horizon == "day":
        raws = [
            _last_session(s, i),
            _close_in_range(s, i),
            _volume(s, i),
            _vs_average(s, i, s.ema5, 5, 0.02, 0.75),
        ]
    elif horizon == "week":
        raws = [
            _vs_average(s, i, s.ema20, 20, 0.04, 1.0),
            _average_cross(
                s,
                i,
                s.ema10,
                s.ema20,
                (10, 20),
                0.02,
                ("short-term momentum is building", "short-term momentum is fading"),
            ),
            _momentum(s, i, 5, 0.05),
            _stretched(s, i),
        ]
    else:
        raws = [
            _vs_average(s, i, s.ema50, 50, 0.08, 1.0),
            _average_cross(
                s,
                i,
                s.ema50,
                s.ema200,
                (50, 200),
                0.05,
                ("a long-term uptrend", "a long-term downtrend"),
            ),
            _momentum(s, i, 20, 0.10),
        ]
    return [r for r in raws if r is not None]


# THE SCORE: weighted average of the factor readings, times 100.
# score = 100 * sum(impact * weight) / sum(weight), giving -100..+100.
def _score(raws: list[_Raw]) -> float:
    total_weight = sum(w for _, _, w, _ in raws)
    if total_weight <= 0:
        return 0.0
    return 100.0 * sum(impact * w for _, impact, w, _ in raws) / total_weight


# Direction from the score: >= +15 bullish, <= -15 bearish, else neutral.
def _direction(score: float) -> str:
    if score >= NEUTRAL_BAND:
        return "bullish"
    if score <= -NEUTRAL_BAND:
        return "bearish"
    return "neutral"


# ----------------------------------------------------------- news tone -----

_POSITIVE = (
    "beat",
    "beats",
    "tops",
    "surge",
    "surges",
    "soar",
    "soars",
    "jump",
    "jumps",
    "rally",
    "rallies",
    "record",
    "raises",
    "raised",
    "hikes",
    "upgrade",
    "upgraded",
    "outperform",
    "buyback",
    "approval",
    "approved",
    "wins",
    "awarded",
    "partnership",
    "expands",
    "strong",
    "bullish",
    "gains",
    "rises",
    "climbs",
    "boost",
    "boosts",
    "profit",
)
_NEGATIVE = (
    "miss",
    "misses",
    "falls",
    "fall",
    "drops",
    "drop",
    "plunge",
    "plunges",
    "slump",
    "slumps",
    "sinks",
    "tumbles",
    "cuts",
    "cut",
    "downgrade",
    "downgraded",
    "lawsuit",
    "sues",
    "sued",
    "probe",
    "investigation",
    "recall",
    "delay",
    "delays",
    "layoff",
    "layoffs",
    "warning",
    "warns",
    "weak",
    "bearish",
    "decline",
    "declines",
    "resigns",
    "fraud",
    "bankruptcy",
    "halts",
    "loss",
    "losses",
    "slows",
    "concerns",
)
_POSITIVE_RE = re.compile(r"\b(" + "|".join(_POSITIVE) + r")\b")
_NEGATIVE_RE = re.compile(r"\b(" + "|".join(_NEGATIVE) + r")\b")


def headline_tone(text: str) -> float:
    """-1..1 from a simple keyword reading of a headline; 0 if no cue words."""
    lowered = text.lower()
    pos = len(_POSITIVE_RE.findall(lowered))
    neg = len(_NEGATIVE_RE.findall(lowered))
    if pos + neg == 0:
        return 0.0
    return (pos - neg) / (pos + neg)


# Word for a tone value: positive, negative or neutral.
def _tone_word(tone: float) -> str:
    if tone > 0:
        return "positive"
    if tone < 0:
        return "negative"
    return "neutral"


# Removes duplicate headlines (same text from two providers), newest first.
def _dedupe_news(news: list[tuple[NewsItem, str]]) -> list[tuple[NewsItem, str]]:
    seen: set[str] = set()
    unique: list[tuple[NewsItem, str]] = []
    for item, provider in sorted(news, key=lambda p: p[0].published_at, reverse=True):
        key = " ".join(item.headline.lower().split())
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append((item, provider))
    return unique


# CONTEXT factor: tone of recent headlines (positive/negative cue words).
# More positive than negative headlines leans bullish, and vice versa.
# Counts most for the DAY horizon (weight 1.5) and least for MONTH (0.5).
def _news_factor(
    news: list[tuple[NewsItem, str]], now: datetime, days: int, weight: float
) -> _Raw | None:
    recent = [
        item for item, _ in news if item.published_at >= now - timedelta(days=days)
    ]
    if not recent:
        return None
    toned = [(item, headline_tone(item.headline)) for item in recent]
    leaning = [(item, t) for item, t in toned if t != 0]
    if not leaning:
        return (
            "News tone",
            0.0,
            weight,
            f"{len(recent)} headline(s) in the last {days} days, none clearly "
            "positive or negative.",
        )
    mean = sum(t for _, t in leaning) / len(leaning)
    # Fewer than three opinionated headlines is thin evidence; scale it down.
    impact = _clamp(mean * min(len(leaning) / 3, 1.0))
    positive = sum(1 for _, t in leaning if t > 0)
    negative = len(leaning) - positive
    example = max(leaning, key=lambda pair: abs(pair[1]))[0].headline
    if len(example) > 90:
        example = example[:87] + "..."
    return (
        "News tone",
        impact,
        weight,
        f"Of {len(recent)} headline(s) in the last {days} days, {positive} read "
        f'positive and {negative} negative, e.g. "{example}".',
    )


# ------------------------------------------------------- other context -----


# CONTEXT factor: an earnings report in the last week. Beating analysts'
# estimate leans bullish, missing leans bearish, scaled by the surprise.
def _earnings_factor(
    earnings: list[EarningsSurprise], now: datetime, weight: float
) -> _Raw | None:
    recent = [
        e
        for e in earnings
        if e.reported_at >= now - timedelta(days=EARNINGS_LOOKBACK_DAYS)
    ]
    if not recent:
        return None
    latest = max(recent, key=lambda e: e.reported_at)
    pct = latest.surprise_pct
    verb = "beat" if pct >= 0 else "missed"
    return (
        "Latest earnings",
        _clamp(pct / 10.0),
        weight,
        f"Earnings {verb} expectations by {abs(pct):.1f}% "
        f"({latest.eps_actual:.2f} vs {latest.eps_estimate:.2f} per share).",
    )


# CONTEXT factor (WEEK and MONTH): insider trading. Net dollars bought
# minus sold by executives and directors; net buying leans bullish.
def _insider_factor(
    insiders: list[InsiderTransaction], now: datetime, days: int, weight: float
) -> _Raw | None:
    recent = [t for t in insiders if t.filed_at >= now - timedelta(days=days)]
    if not recent:
        return None
    bought = sum(t.value_usd for t in recent if t.is_purchase)
    sold = sum(t.value_usd for t in recent if not t.is_purchase)
    net = bought - sold
    if net > 0:
        return (
            "Insider trades",
            _clamp(net / 1_000_000),
            weight,
            f"Company insiders bought a net ${net:,.0f} of stock on the open "
            f"market in the last {days} days.",
        )
    # Insiders sell for many personal reasons (taxes, diversification), so net
    # selling is weaker evidence than buying and counts for half.
    return (
        "Insider trades",
        _clamp(net / 1_000_000) * 0.5,
        weight,
        f"Company insiders sold a net ${-net:,.0f} of stock in the last {days} "
        "days. Insiders sell for many personal reasons, so this counts for less "
        "than buying would.",
    )


# CONTEXT factor: last close vs the session's VWAP (volume-weighted
# average price). Closing above the average price paid leans bullish.
def _vwap_factor(intraday: list[Bar]) -> _Raw | None:
    if not intraday:
        return None
    last_day = intraday[-1].ts.date()
    session = [b for b in intraday if b.ts.date() == last_day]
    volume = sum(b.volume for b in session)
    if volume <= 0:
        return None
    vwap = sum((b.high + b.low + b.close) / 3 * b.volume for b in session) / volume
    gap = session[-1].close / vwap - 1
    side = "above" if gap >= 0 else "below"
    meaning = "buyers" if gap >= 0 else "sellers"
    return (
        "Average traded price",
        _clamp(gap / 0.005),
        0.75,
        f"Finished {_pct(gap)} {side} the session's average traded price "
        f"(VWAP), a sign {meaning} had the upper hand.",
    )


# --------------------------------------------------------- track record ----


def classify_reliability(
    samples: int, hit_rate: float | None, base_rate: float | None, days: int
) -> tuple[str, float, float | None]:
    """(reliability key, effective samples, z-score) for a track record.

    Outcome windows overlap: a signal that holds for a week of consecutive
    days produces five "samples" that share most of their future. Dividing
    by the horizon length approximates the number of independent outcomes,
    which is what any honest test has to use. With three years of daily data
    a monthly signal rarely clears the bar, and the label says so.

    The hit rate is compared with the stock's own base rate for the same
    direction and horizon (a one-sample z-test of a proportion), so a signal
    is only "supported" if it beat what simply holding would have shown.
    """
    effective = samples / days if days > 1 else float(samples)
    if (
        hit_rate is None
        or base_rate is None
        or samples < MIN_TRACK_SAMPLES
        or effective < MIN_EFFECTIVE_SAMPLES
        or not 0.0 < base_rate < 1.0
    ):
        return "insufficient", effective, None
    z = (hit_rate - base_rate) / math.sqrt(base_rate * (1 - base_rate) / effective)
    edge = hit_rate - base_rate
    if edge <= -0.05 and z <= -1.0:
        return "conflicting", effective, z
    if edge >= 0.05 and z >= 1.645:
        return "strong", effective, z
    if edge >= 0.03 and z >= 1.0:
        return "moderate", effective, z
    return "weak", effective, z


_NOT_A_GUARANTEE = " Past results do not guarantee future results."


def _track_record(s: _Series, horizon: str, days: int) -> TrackRecord | None:
    """How often past chart setups like today's played out on this ticker."""
    last = len(s.bars) - 1
    if last < 1:
        return None
    today = _direction(_score(_chart_factors(s, last, horizon)))
    if today == "neutral":
        return None

    if last - days < _TRACK_WARMUP[horizon]:
        return TrackRecord(
            direction=today,
            samples=0,
            hit_rate=None,
            base_rate=None,
            edge=None,
            summary="Too little price history to measure a track record yet.",
        )
    samples = hits = base_hits = base_total = 0
    for i in range(_TRACK_WARMUP[horizon], last - days + 1):
        future, now_close = s.close[i + days], s.close[i]
        raws = _chart_factors(s, i, horizon)
        if not raws:
            continue
        went_up = future > now_close
        moved_our_way = went_up if today == "bullish" else future < now_close
        base_total += 1
        base_hits += moved_our_way
        if _direction(_score(raws)) == today:
            samples += 1
            hits += moved_our_way

    word = "higher" if today == "bullish" else "lower"
    period = "the next session" if days == 1 else f"{days} sessions later"
    base_rate = base_hits / base_total if base_total else None
    hit_rate = hits / samples if samples >= MIN_TRACK_SAMPLES else None
    reliability, effective, _ = classify_reliability(samples, hit_rate, base_rate, days)
    edge = (
        hit_rate - base_rate if hit_rate is not None and base_rate is not None else None
    )

    if reliability == "insufficient":
        summary = (
            f"Only {samples} similar chart setup(s), about {effective:.0f} "
            "independent period(s), in this ticker's recent history: too few "
            "to judge how reliable this signal is."
        )
    else:
        summary = (
            f"After {samples} similar chart setups in this ticker's recent "
            f"history, the price was {word} {period} {hit_rate:.0%} of the time "
            f"(on a typical day: {base_rate:.0%})."
        )
        summary += {
            "strong": " That is clearly better than a typical day.",
            "moderate": " That is somewhat better than a typical day.",
            "weak": (
                " That is about the same as a typical day, so this signal has "
                "added little in the past."
            ),
            "conflicting": (
                " That is worse than a typical day: this signal has not been "
                "reliable for this stock, and similar setups have more often "
                "been followed by a move the other way."
            ),
        }[reliability]
    summary += _NOT_A_GUARANTEE
    return TrackRecord(
        direction=today,
        samples=samples,
        hit_rate=round(hit_rate, 4) if hit_rate is not None else None,
        base_rate=round(base_rate, 4) if base_rate is not None else None,
        edge=round(edge, 4) if edge is not None else None,
        summary=summary,
        effective_samples=round(effective, 1),
        reliability=reliability,
    )


# ---------------------------------------------------------------- compose --


# The New York (Eastern Time) calendar date for a UTC timestamp.
def _et_date(ts: datetime) -> date:
    return (ts - timedelta(hours=et_utc_offset_hours(ts))).date()


def is_market_open(now: datetime) -> bool:
    """Regular session, weekdays. Exchange holidays are not modelled."""
    if _et_date(now).weekday() >= 5:
        return False
    return session_open_utc(now) <= now < rth_close_utc(now)


# Strength label from the score's size: >= 60 strong, >= 35 moderate,
# otherwise slight. Neutral readings are "mixed".
def _strength(direction: str, score: float) -> str:
    if direction == "neutral":
        return "mixed"
    size = abs(score)
    if size >= STRONG_FROM:
        return "strong"
    if size >= MODERATE_FROM:
        return "moderate"
    return "slight"


# One-sentence summary for a horizon, naming the factors that pushed the
# score most in its direction.
def _summary(label: str, direction: str, factors: list[Factor]) -> str:
    lead = {
        "bullish": f"Leaning bullish for the {label.lower()}",
        "bearish": f"Leaning bearish for the {label.lower()}",
        "neutral": f"No clear direction for the {label.lower()}",
    }[direction]
    drivers = sorted(
        (f for f in factors if f.contribution != 0),
        key=lambda f: abs(f.contribution),
        reverse=True,
    )[:2]
    if not drivers:
        return lead + "."
    reasons = " ".join(d.detail for d in drivers)
    return f"{lead}. {reasons}"


def _warnings_and_assessment(
    *,
    label: str,
    days: int,
    direction: str,
    technical: str,
    has_chart: bool,
    record: TrackRecord | None,
    news_raw: _Raw | None,
    rsi: float | None,
    upcoming: ScheduledEarnings | None,
    today: date,
) -> tuple[list[Warning], str, str]:
    """Contradictions and risks for one horizon, and the overall verdict."""
    warnings: list[Warning] = []
    reliability = record.reliability if record else "untested"
    period = label.lower()

    if not has_chart:
        warnings.append(
            Warning(
                "insufficient_data",
                "info",
                f"There is not enough price history to judge the {period}.",
            )
        )
    if reliability == "conflicting":
        warnings.append(
            Warning(
                "historical_contradiction",
                "warning",
                f"The chart looks {technical}, but similar setups on this stock "
                "have more often been followed by a move the other way.",
            )
        )
    if technical != "neutral" and direction != "neutral" and technical != direction:
        warnings.append(
            Warning(
                "chart_context_conflict",
                "warning",
                f"The chart alone looks {technical}; news, earnings or insider "
                f"activity tip the overall read to {direction}.",
            )
        )
    if news_raw is not None and technical != "neutral" and abs(news_raw[1]) >= 0.3:
        news_lean = "bullish" if news_raw[1] > 0 else "bearish"
        if news_lean != technical:
            tone = "positive" if news_raw[1] > 0 else "negative"
            warnings.append(
                Warning(
                    "news_conflict",
                    "warning",
                    f"Recent news reads {tone} while the chart looks {technical}.",
                )
            )
    if rsi is not None and (
        (rsi >= 70 and direction == "bullish") or (rsi <= 30 and direction == "bearish")
    ):
        verb = "risen" if rsi >= 70 else "fallen"
        warnings.append(
            Warning(
                "overextended",
                "caution",
                f"The price has {verb} unusually fast (RSI {rsi:.0f}); extended "
                "moves often pause or reverse.",
            )
        )
    # ~7 calendar days per 5 trading sessions, plus a day of slack.
    if upcoming and (upcoming.report_date - today).days <= days * 7 // 5 + 1:
        warnings.append(
            Warning(
                "event_risk",
                "caution",
                f"Earnings on {upcoming.report_date.strftime('%b %d')} fall within "
                "this period; prices often jump on earnings, in either direction.",
            )
        )

    kinds = {w.kind for w in warnings}
    # Contradictions outrank "mixed": a neutral read produced by evidence
    # pulling in opposite directions is a conflict, not an absence of signal.
    if not has_chart:
        assessment = "insufficient"
    elif kinds & {
        "historical_contradiction",
        "chart_context_conflict",
        "news_conflict",
    }:
        assessment = "conflicting"
    elif direction == "neutral":
        assessment = "mixed"
    elif reliability in ("strong", "moderate"):
        assessment = "supported"
    else:
        assessment = "unconfirmed"
    return warnings, assessment, reliability


# Builds one horizon: chart factors + context factors -> score -> direction
# and strength, then attaches the track record, warnings and assessment.
def _horizon(
    inputs: OutlookInputs,
    series: _Series,
    news,
    key: str,
    label: str,
    days: int,
    upcoming: ScheduledEarnings | None = None,
) -> HorizonOutlook:
    raws: list[tuple[_Raw, str]] = []
    if series.bars:
        raws += [
            (r, "chart") for r in _chart_factors(series, len(series.bars) - 1, key)
        ]

    news_days = {"day": 3, "week": NEWS_LOOKBACK_DAYS, "month": NEWS_LOOKBACK_DAYS}[key]
    weights = {
        "day": {"news": 1.5, "earnings": 1.5, "insider": None},
        "week": {"news": 1.0, "earnings": 1.0, "insider": 1.0},
        "month": {"news": 0.5, "earnings": 0.5, "insider": 1.0},
    }[key]
    context: list[tuple[_Raw | None, str]] = [
        (_news_factor(news, inputs.now, news_days, weights["news"]), "news"),
        (
            _earnings_factor(inputs.earnings, inputs.now, weights["earnings"]),
            "earnings",
        ),
    ]
    if weights["insider"] is not None:
        insider_days = 30 if key == "week" else INSIDER_LOOKBACK_DAYS
        context.append(
            (
                _insider_factor(
                    inputs.insiders, inputs.now, insider_days, weights["insider"]
                ),
                "insider",
            )
        )
    if key == "day":
        context.append((_vwap_factor(inputs.intraday), "chart"))
    raws += [(r, kind) for r, kind in context if r is not None]

    has_chart = any(kind == "chart" for _, kind in raws)
    technical_score = _score([r for r, kind in raws if kind == "chart"])
    technical = _direction(technical_score) if has_chart else "neutral"
    news_raw = next((r for r, kind in raws if kind == "news"), None)
    total_weight = sum(r[2] for r, _ in raws)
    factors = [
        Factor(
            name=name,
            detail=detail,
            contribution=round(100.0 * impact * w / total_weight, 1)
            if total_weight
            else 0.0,
            kind=kind,
        )
        for (name, impact, w, detail), kind in raws
    ]
    score = _score([r for r, _ in raws])
    summary = None
    if not has_chart:
        # News and filings alone are too thin to call a direction: show them
        # for information, but do not let them produce a lean.
        factors = [replace(f, contribution=0.0) for f in factors]
        score = 0.0
        summary = (
            f"Not enough price history to judge the {label.lower()} "
            f"(only {len(series.bars)} trading days available)."
        )
    direction = _direction(score)
    record = _track_record(series, key, days) if series.bars else None
    warnings, assessment, reliability = _warnings_and_assessment(
        label=label,
        days=days,
        direction=direction,
        technical=technical,
        has_chart=has_chart,
        record=record,
        news_raw=news_raw,
        rsi=series.rsi14[-1] if series.bars else None,
        upcoming=upcoming,
        today=_et_date(inputs.now),
    )
    return HorizonOutlook(
        key=key,
        label=label,
        days=days,
        direction=direction,
        score=round(score),
        strength=_strength(direction, score),
        summary=summary or _summary(label, direction, factors),
        factors=sorted(factors, key=lambda f: abs(f.contribution), reverse=True),
        track_record=record,
        definition=HORIZON_DEFINITIONS[key],
        technical_direction=technical,
        signal_strength=min(100, round(abs(technical_score))) if has_chart else 0,
        reliability=reliability,
        reliability_label=RELIABILITY_LABELS[reliability],
        assessment=assessment,
        assessment_label=ASSESSMENT_LABELS[assessment],
        warnings=warnings,
    )


def _regular_hours(bars: list[Bar]) -> list[Bar]:
    """Drop pre- and after-market bars: thin trading that the daily close and
    the session's average price should not include."""
    return [b for b in bars if session_open_utc(b.ts) <= b.ts < rth_close_utc(b.ts)]


# First words of company names too common to identify the company on their own.
_GENERIC_NAME_WORDS = frozenset(
    {
        "the",
        "first",
        "general",
        "american",
        "united",
        "international",
        "national",
        "global",
        "advanced",
        "new",
        "royal",
        "bank",
        "great",
    }
)


def _mentions_company(headline: str, ticker: str, name: str) -> bool:
    """Whether a headline is actually about this company.

    Provider "company news" feeds include market roundups that merely tag the
    symbol; letting those set the tone would score noise.
    """
    if re.search(rf"(?<![A-Za-z]){re.escape(ticker)}(?![A-Za-z])", headline):
        return True
    words = re.findall(r"[A-Za-z0-9&']+", name.lower())
    if not words:
        return False
    keyword = words[0] if words[0] not in _GENERIC_NAME_WORDS else " ".join(words[:2])
    if len(keyword) < 3:
        return False
    return re.search(rf"\b{re.escape(keyword)}\b", headline.lower()) is not None


def compute_outlook(inputs: OutlookInputs) -> TickerOutlook:
    """Pure: everything needed is in `inputs`; no I/O happens here."""
    daily = sorted(inputs.daily, key=lambda b: b.ts)
    series = _Series.of(daily)
    notes = list(inputs.notes)
    inputs.intraday = _regular_hours(sorted(inputs.intraday, key=lambda b: b.ts))
    all_news = _dedupe_news(inputs.news)
    news = [
        (item, provider)
        for item, provider in all_news
        if _mentions_company(item.headline, inputs.ticker, inputs.name)
    ]
    if len(news) < len(all_news):
        notes.append(
            f"Ignored {len(all_news) - len(news)} headline(s) that did not "
            "mention the company by name or ticker."
        )

    price = change = None
    as_of = session = None
    if daily:
        price, as_of = daily[-1].close, daily[-1].ts
        previous = daily[-2].close if len(daily) >= 2 else None
        if inputs.intraday:
            latest = inputs.intraday[-1]
            # Intraday bars are fresher than the hourly-cached daily bars. If
            # they belong to a newer session, yesterday's close is daily[-1].
            if _et_date(latest.ts) > _et_date(daily[-1].ts):
                previous = daily[-1].close
            price, as_of = latest.close, latest.ts
        if previous:
            change = round((price / previous - 1) * 100, 2)
        session = _et_date(as_of)
    elif inputs.intraday:
        price, as_of = inputs.intraday[-1].close, inputs.intraday[-1].ts
        session = _et_date(as_of)
        notes.append(
            "Daily price history was unavailable; trend measures were skipped."
        )
    else:
        notes.append(
            "No price history was available, so only news and filings were used."
        )

    market_open = (
        inputs.market_open
        if inputs.market_open is not None
        else is_market_open(inputs.now)
    )
    if session is not None:
        if market_open:
            notes.append(
                "The market is open: today's figures are partial and prices are "
                "about 15 minutes delayed."
            )
        else:
            notes.append(
                f"The market is closed: this reads the session of "
                f"{session.strftime('%a %b %d, %Y')}."
            )
    if len(daily) < 200:
        notes.append(
            f"Only {len(daily)} days of price history: some long-term measures "
            "were skipped."
        )

    upcoming = None
    today = _et_date(inputs.now)
    future = sorted(
        (e for e in inputs.upcoming if e.report_date >= today),
        key=lambda e: e.report_date,
    )
    if future:
        upcoming = future[0]
        notes.append(
            f"Earnings are expected on {upcoming.report_date.strftime('%b %d')}: "
            "prices often move sharply around earnings, in either direction."
        )

    horizons = [
        _horizon(inputs, series, news, key, label, days, upcoming)
        for key, label, days in HORIZONS
    ]
    ticker_warnings: list[Warning] = []
    leans = {h.key: h.direction for h in horizons if h.direction != "neutral"}
    if {"bullish", "bearish"} <= set(leans.values()):
        detail = ", ".join(
            f"{HORIZON_DEFINITIONS[k].split(' (')[0].lower()} {v}"
            for k, v in leans.items()
        )
        ticker_warnings.append(
            Warning(
                "horizon_disagreement",
                "warning",
                f"Short- and longer-term signals point different ways ({detail}).",
            )
        )
    sparkline = [round(b.close, 4) for b in daily[-30:]]
    if (
        daily
        and inputs.intraday
        and _et_date(inputs.intraday[-1].ts) > _et_date(daily[-1].ts)
    ):
        sparkline = (sparkline + [round(inputs.intraday[-1].close, 4)])[-30:]
    relative_volume = None
    if len(daily) >= 21:
        prior = sum(b.volume for b in daily[-21:-1]) / 20
        if prior > 0:
            relative_volume = round(daily[-1].volume / prior, 2)
    headlines = [
        Headline(
            headline=item.headline,
            published_at=item.published_at,
            url=item.url,
            provider=provider,
            tone=_tone_word(headline_tone(item.headline)),
        )
        for item, provider in news[:MAX_HEADLINES]
    ]
    return TickerOutlook(
        ticker=inputs.ticker,
        name=inputs.name,
        as_of=as_of,
        session_date=session,
        market_open=market_open,
        price=round(price, 4) if price is not None else None,
        change_pct=change,
        horizons=horizons,
        headlines=headlines,
        upcoming_earnings=upcoming,
        notes=notes,
        warnings=ticker_warnings,
        sparkline=sparkline,
        relative_volume=relative_volume,
        industry=inputs.industry,
    )


# ------------------------------------------------------------- gathering ---


async def build_outlook(
    ticker: str,
    services,
    now: datetime | None = None,
    *,
    light: bool = False,
    name: str = "",
) -> TickerOutlook:
    """Fetch everything the outlook needs (concurrently) and compute it.

    Every source is optional: a failing provider becomes a note, never an
    error, so one dead API cannot blank a ticker's card. Options flow is left
    out on purpose: its provider is still a mock, and fake data must not move
    a real score.

    `light` reads only price history and Alpaca headlines (no Finnhub or SEC
    calls). The Discover scanner uses it to cover many tickers inside the
    free-tier rate limits; the result says so in its notes.
    """
    now = now or datetime.now(timezone.utc)
    week_ago = now - timedelta(days=NEWS_LOOKBACK_DAYS)

    # Placeholder for a source that is skipped, so every slot in the
    # asyncio.gather() call below still has something to await.
    async def nothing(value):
        return value

    fundamentals = services.fundamentals
    sources: list[tuple[str, object]] = [
        ("price history", services.market_data.get_daily_bars(ticker, DAILY_HISTORY)),
        ("intraday prices", services.market_data.get_bars(ticker, 200)),
        ("news", services.market_data.get_news(ticker, week_ago)),
        ("market session", load_session(services.market_data, now)),
    ]
    if light:
        sources += [
            ("news", nothing([])),
            ("earnings", nothing([])),
            ("earnings calendar", nothing([])),
            ("insider filings", nothing([])),
            ("company profile", nothing(None)),
        ]
    else:
        sources += [
            ("news", fundamentals.get_company_news(ticker, week_ago)),
            (
                "earnings",
                fundamentals.get_earnings_surprises(
                    ticker, now - timedelta(days=EARNINGS_LOOKBACK_DAYS)
                ),
            ),
            (
                "earnings calendar",
                fundamentals.get_upcoming_earnings(ticker, UPCOMING_EARNINGS_DAYS),
            ),
            (
                "insider filings",
                services.filings.get_form4(
                    ticker, now - timedelta(days=INSIDER_LOOKBACK_DAYS)
                ),
            ),
            ("company profile", fundamentals.get_company_profile(ticker)),
        ]
    labels = [label for label, _ in sources]
    results = await asyncio.gather(*(c for _, c in sources), return_exceptions=True)
    failed = sorted(
        {label for label, r in zip(labels, results) if isinstance(r, BaseException)}
    )
    for label, r in zip(labels, results):
        if isinstance(r, BaseException):
            logger.warning("Outlook %s failed for %s: %s", label, ticker, r)

    # A gathered result, or `empty` if that source failed or returned None.
    # A failing provider therefore removes its factors instead of crashing.
    def ok(value, empty):
        return empty if isinstance(value, BaseException) or value is None else value

    daily, intraday, alpaca_news = (
        ok(results[0], []),
        ok(results[1], []),
        ok(results[2], []),
    )
    session = ok(results[3], None)
    finnhub_news, earnings, upcoming, insiders = (
        ok(results[4], []),
        ok(results[5], []),
        ok(results[6], []),
        ok(results[7], []),
    )
    profile = ok(results[8], None)

    selection = getattr(services, "selection", {})
    news = [(n, selection.get("market_data", "")) for n in alpaca_news] + [
        (n, selection.get("fundamentals", "")) for n in finnhub_news
    ]
    notes = []
    if failed:
        notes.append("Could not load: " + ", ".join(failed) + ".")
    if light:
        notes.append(
            "Quick scan: based on price history and headlines only. Open the "
            "stock for the full analysis with earnings and insider trades."
        )
    return compute_outlook(
        OutlookInputs(
            ticker=ticker,
            now=now,
            daily=daily,
            intraday=intraday,
            news=news,
            earnings=earnings,
            upcoming=upcoming,
            insiders=insiders,
            name=(profile.name if profile else "") or name,
            industry=profile.industry if profile else "",
            notes=notes,
            market_open=session.state == "regular" if session else None,
        )
    )


# ----------------------------------------------------------------- cache ---

OUTLOOK_CACHE_SECONDS = 90.0
_OUTLOOK_CACHE: dict[tuple, tuple[float, asyncio.Future]] = {}


async def cached_outlook(
    ticker: str, services, *, light: bool = False, name: str = ""
) -> TickerOutlook:
    """`build_outlook` behind a short TTL cache with single-flight.

    The dashboard cards, briefing, attention list and detail page all ask for
    the same tickers within seconds; this computes each once. Keyed by event
    loop (an asyncio future cannot cross loops) and by provider selection, so
    switching between mock and real providers never serves stale data.
    """
    import time

    loop = asyncio.get_running_loop()
    selection = tuple(sorted(getattr(services, "selection", {}).items()))
    key = (id(loop), ticker, light, selection)
    now = time.monotonic()
    for stale in [k for k, (exp, _) in _OUTLOOK_CACHE.items() if exp <= now]:
        _OUTLOOK_CACHE.pop(stale, None)
    hit = _OUTLOOK_CACHE.get(key)
    if hit is not None:
        return await asyncio.shield(hit[1])

    future: asyncio.Future = loop.create_future()
    _OUTLOOK_CACHE[key] = (now + OUTLOOK_CACHE_SECONDS, future)
    try:
        result = await build_outlook(ticker, services, light=light, name=name)
    except BaseException as exc:
        _OUTLOOK_CACHE.pop(key, None)  # never cache a failure
        future.set_exception(exc)
        future.exception()  # mark retrieved: waiters re-raise it themselves
        raise
    future.set_result(result)
    return result


# Empties the in-memory outlook cache (used by tests).
def clear_outlook_cache() -> None:
    _OUTLOOK_CACHE.clear()
