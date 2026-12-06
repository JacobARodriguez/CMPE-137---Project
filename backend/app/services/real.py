"""Real provider clients.

Rules this module keeps:
  * return types match the Protocols in `base.py` exactly
  * all HTTP goes through `app.services.http`, which owns timeouts, retries,
    rate limiting and caching
  * no provider error ever escapes -- every public method degrades to an empty
    list and says so in the log

That last rule is load-bearing. `runner._process_ticker` gathers `get_bars`
without `return_exceptions`, so a raise there loses the whole ticker for the
cycle, and the backtest route awaits it directly, where a raise becomes a 500.

Unusual Whales is still a stub: it is out of scope for this milestone and its
credential is left unset, so `registry` keeps selecting the mock.

Methods that return a single object (`get_snapshot`, `get_company_profile`)
degrade to None instead of an empty list. Every public method rejects a symbol
that fails `normalize_ticker` before building a URL from it.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any

from app.domain import Bar
from app.services import status
from app.services.base import (
    Form4Detail,
    InsiderTrade,
    CompanyProfile,
    EarningsSurprise,
    FilingEvent,
    InsiderTransaction,
    MarketSnapshot,
    NewsItem,
    OptionsFlowEvent,
    ProviderError,
    ProviderPremiumError,
    ScheduledEarnings,
    ServiceNotWired,
    SymbolMatch,
    normalize_ticker,
)
from app.services.http import get_provider_http
from app.services.market_calendar import rth_close_utc, session_open_utc
from app.services.exchange_calendar import (
    TradingDay,
    parse_alpaca_calendar,
    rule_trading_days,
)
from app.services.sec_items import describe
from app.services.symbol_search import clean_name, rank_symbols

logger = logging.getLogger(__name__)

# Bars must contain the whole current session plus enough history for the
# longest trailing indicator (VWAP reclaim looks back 30 bars).
MIN_WARMUP_BARS = 30
# Any real overnight gap is >= 8h even with extended hours, and no intraday
# hole approaches 4h, so this splits sessions without a holiday calendar.
SESSION_GAP = timedelta(hours=4)
_FETCH_DAYS = 4
_MAX_FORM4_DOCS = 10
_NEWS_BODY_LIMIT = 4000
_MAX_NEWS_ITEMS = 50
# A snapshot is the "current price" view, so it is cached far more briefly than
# bars; news and profiles change slowly and are user-initiated, not polled.
SNAPSHOT_CACHE_SECONDS = 10.0
COMPANY_NEWS_CACHE_SECONDS = 300.0
PROFILE_CACHE_SECONDS = 86400.0
# The tradable-asset list is ~6.5 MB and changes daily at most. It is fetched
# once per day and searched in memory, so typing costs no API calls.
ASSETS_CACHE_SECONDS = 86400.0
# Daily bars only change once per session; an hour keeps the outlook fresh
# enough during the day at one request per ticker per hour.
DAILY_BARS_CACHE_SECONDS = 3600.0
# The exchange calendar changes only when a closure is announced.
CALENDAR_CACHE_SECONDS = 21600.0
ASSETS_MAX_BYTES = 20_000_000
# What each Alpaca feed actually is. "iex" is the free real-time feed but covers
# a single venue; "delayed_sip" is the free consolidated tape, 15 minutes late.
_FEED_LABELS: dict[str, tuple[bool, int, str]] = {
    "iex": (True, 0, "IEX exchange only (a small share of consolidated volume)"),
    "delayed_sip": (False, 15, "All US exchanges (SIP), 15-minute delayed"),
    "sip": (True, 0, "All US exchanges (SIP); needs a paid Alpaca data plan"),
}

_warned: set[str] = set()


def _warn_once(key: str, message: str, *args: Any) -> None:
    """First failure is an error with remediation; the rest are warnings."""
    if key not in _warned:
        _warned.add(key)
        logger.error(message, *args)
    else:
        logger.warning(message, *args)


# Collects only the visible text of an HTML snippet (tags are dropped).
class _TextExtractor(HTMLParser):
    # Start with an empty list of text fragments.
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    # Called by HTMLParser for each run of text between tags.
    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    # The collected text with whitespace collapsed to single spaces.
    def text(self) -> str:
        return " ".join("".join(self._parts).split())


# Turns HTML (as some news summaries arrive) into plain text. If the
# markup is broken, fall back to the raw string with whitespace tidied.
def _strip_html(raw: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:  # noqa: BLE001 - malformed markup must not lose the item
        return " ".join(raw.split())
    return parser.text()


def _parse_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp into an aware UTC datetime.

    Everything downstream compares against `utcnow()`, and a naive value would
    also change every dedup hash, so this never returns naive.
    """
    text = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class AlpacaMarketData:
    """Alpaca market data.

    Bars:  GET https://data.alpaca.markets/v2/stocks/{symbol}/bars
    News:  GET https://data.alpaca.markets/v1beta1/news
    Auth:  APCA-API-KEY-ID / APCA-API-SECRET-KEY headers
    """

    BARS_URL = "https://data.alpaca.markets/v2/stocks/{symbol}/bars"
    SNAPSHOT_URL = "https://data.alpaca.markets/v2/stocks/{symbol}/snapshot"
    NEWS_URL = "https://data.alpaca.markets/v1beta1/news"

    # Stores the credentials and default settings; configure() can override
    # the feed, delay and cache settings from .env.
    def __init__(self, api_key: str, api_secret: str) -> None:
        self._api_key = api_key
        self._api_secret = api_secret
        self._feed = "iex"
        self._snapshot_feed = "iex"
        self._trading_url = "https://paper-api.alpaca.markets"
        self._delay_minutes = 16
        self._cache_ttl = 55.0

    # Applies provider tuning from the settings (feed, delay, cache time).
    def configure(
        self,
        *,
        feed: str,
        delay_minutes: int,
        cache_ttl: float,
        snapshot_feed: str | None = None,
        trading_url: str | None = None,
    ) -> None:
        self._feed = feed
        self._delay_minutes = delay_minutes
        self._cache_ttl = cache_ttl
        if snapshot_feed:
            self._snapshot_feed = snapshot_feed
        if trading_url:
            self._trading_url = trading_url.rstrip("/")

    # How many minutes behind real time the bars are (free-plan embargo).
    @property
    def bars_delay_minutes(self) -> int:
        return self._delay_minutes

    # Shared, rate-limited HTTP client with the Alpaca auth headers attached.
    def _http(self):
        return get_provider_http(
            "alpaca",
            headers={
                "APCA-API-KEY-ID": self._api_key,
                "APCA-API-SECRET-KEY": self._api_secret,
            },
            rate_per_sec=3.0,
        )

    # Recent 1-minute bars for the ticker (used by the rules and backtests).
    async def get_bars(self, ticker: str, limit: int) -> list[Bar]:
        symbol = normalize_ticker(ticker)
        if symbol is None:
            return []
        ticker = symbol
        try:
            now = datetime.now(timezone.utc)
            # The free Basic plan withholds the most recent 15 minutes; asking
            # for it is a 403, not an empty result.
            # Truncated to the minute: these timestamps are part of the cache
            # key, and second-level precision made every call a cache miss.
            end = (now - timedelta(minutes=self._delay_minutes)).replace(
                second=0, microsecond=0
            )
            start = end - timedelta(days=_FETCH_DAYS)
            payload = await self._http().get_json(
                self.BARS_URL.format(symbol=ticker),
                params={
                    "timeframe": "1Min",
                    "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "limit": 10000,
                    "adjustment": "raw",
                    "feed": self._feed,
                    "sort": "asc",
                },
                ttl=self._cache_ttl,
            )
            raw = (payload or {}).get("bars") or []
            return _select_series(_to_bars(raw), limit)
        except Exception as exc:  # noqa: BLE001 - see module docstring
            _warn_once(
                "alpaca_bars",
                "Alpaca bars unavailable for %s (%s). Check ALPACA_API_KEY/SECRET, "
                "the %s feed entitlement, and the free-tier 15-minute embargo.",
                ticker,
                exc,
                self._feed,
            )
            return []

    # Daily bars covering roughly the last `days` trading days (used by the
    # outlook engine and the Discover scan).
    async def get_daily_bars(self, ticker: str, days: int) -> list[Bar]:
        symbol = normalize_ticker(ticker)
        if symbol is None or days <= 0:
            return []
        try:
            # Truncated to the hour so the hourly cache can actually hit.
            end = (
                datetime.now(timezone.utc) - timedelta(minutes=self._delay_minutes)
            ).replace(minute=0, second=0, microsecond=0)
            # ~252 sessions a year: 1.5x calendar days plus slack for holidays.
            start = end - timedelta(days=int(days * 1.5) + 10)
            payload = await self._http().get_json(
                self.BARS_URL.format(symbol=symbol),
                params={
                    "timeframe": "1Day",
                    "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "limit": 10000,
                    # Adjusted, so a split does not read as a 75% crash.
                    "adjustment": "all",
                    "feed": self._feed,
                    "sort": "asc",
                },
                ttl=DAILY_BARS_CACHE_SECONDS,
            )
            return _to_bars((payload or {}).get("bars") or [])[-days:]
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                "alpaca_daily",
                "Alpaca daily bars unavailable for %s (%s)",
                symbol,
                exc,
            )
            return []

    # Alpaca news headlines for the ticker published since `since`.
    async def get_news(self, ticker: str, since: datetime) -> list[NewsItem]:
        if normalize_ticker(ticker) is None:
            return []
        try:
            payload = await self._http().get_json(
                self.NEWS_URL,
                params={
                    "symbols": ticker,
                    "start": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "limit": 50,
                    "sort": "desc",
                    "include_content": "true",
                    "exclude_contentless": "true",
                },
                ttl=self._cache_ttl,
            )
            items: list[NewsItem] = []
            for row in (payload or {}).get("news") or []:
                try:
                    body = _strip_html(row.get("content") or row.get("summary") or "")
                    items.append(
                        NewsItem(
                            # Attributed to the ticker we asked about: a wire
                            # story tagged with five symbols must not land on
                            # whichever one happens to sort first.
                            ticker=ticker.upper(),
                            headline=(row.get("headline") or "").strip(),
                            body=body[:_NEWS_BODY_LIMIT],
                            # `created_at`, never `updated_at` -- the news event
                            # key includes this, so a wire correction would
                            # otherwise re-fire the same story.
                            published_at=_parse_utc(row["created_at"]),
                            url=row.get("url") or None,
                            source=str(row.get("source") or ""),
                        )
                    )
                except Exception:  # noqa: BLE001 - one bad row, not the batch
                    logger.debug("Skipped malformed Alpaca news row", exc_info=True)
            return items
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                "alpaca_news", "Alpaca news unavailable for %s (%s)", ticker, exc
            )
            return []

    # Latest trade, quote and daily bar for the ticker.
    async def get_snapshot(self, ticker: str) -> MarketSnapshot | None:
        symbol = normalize_ticker(ticker)
        if symbol is None:
            return None
        try:
            payload = await self._http().get_json(
                self.SNAPSHOT_URL.format(symbol=symbol),
                params={"feed": self._snapshot_feed},
                ttl=SNAPSHOT_CACHE_SECONDS,
            )
        except ProviderError as exc:
            if exc.status in (404, 422):
                # Unknown symbol: an expected answer, not a provider fault.
                logger.debug("No Alpaca snapshot for %s (%s)", symbol, exc)
                return None
            _warn_once(
                "alpaca_snapshot",
                "Alpaca snapshot unavailable for %s (%s). The free plan allows "
                "ALPACA_SNAPSHOT_FEED=iex or delayed_sip.",
                symbol,
                exc,
            )
            return None
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                "alpaca_snapshot",
                "Alpaca snapshot unavailable for %s (%s). The free plan allows "
                "ALPACA_SNAPSHOT_FEED=iex or delayed_sip.",
                symbol,
                exc,
            )
            return None
        return _snapshot_from_payload(symbol, payload, self._snapshot_feed)

    async def get_trading_calendar(
        self, start: date, end: date
    ) -> tuple[list[TradingDay], str]:
        """Alpaca's exchange calendar; the NYSE rules if it is unreachable."""
        try:
            payload = await self._http().get_json(
                f"{self._trading_url}/v2/calendar",
                params={"start": start.isoformat(), "end": end.isoformat()},
                ttl=CALENDAR_CACHE_SECONDS,
            )
            days = parse_alpaca_calendar(payload if isinstance(payload, list) else [])
            if days:
                return days, "alpaca"
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                "alpaca_calendar",
                "Alpaca calendar unavailable (%s); using NYSE holiday rules",
                exc,
            )
        return rule_trading_days(start, end), "rules"

    # Ticker autocomplete: searches the list of tradable US stocks (fetched
    # once a day and kept in memory) by ticker prefix or company name.
    async def search_symbols(self, query: str, limit: int) -> list[SymbolMatch]:
        try:
            payload = await self._http().get_json(
                f"{self._trading_url}/v2/assets",
                params={"status": "active", "asset_class": "us_equity"},
                ttl=ASSETS_CACHE_SECONDS,
                max_bytes=ASSETS_MAX_BYTES,
            )
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                "alpaca_assets",
                "Alpaca asset list unavailable (%s); ticker search is empty. "
                "Check ALPACA_TRADING_URL matches the key type (paper or live).",
                exc,
            )
            return []
        return rank_symbols(_asset_index(payload), query, limit)


# (payload, index) for the most recent asset list. Holding the payload keeps
# the identity check sound, and saves rebuilding ~14k entries per keystroke.
_ASSET_INDEX: tuple[Any, list[SymbolMatch]] | None = None


# Builds (and caches) the searchable list of active, tradable symbols
# from the raw asset payload.
def _asset_index(payload: Any) -> list[SymbolMatch]:
    global _ASSET_INDEX
    if _ASSET_INDEX is not None and _ASSET_INDEX[0] is payload:
        return _ASSET_INDEX[1]
    index: list[SymbolMatch] = []
    for row in payload if isinstance(payload, list) else []:
        try:
            if not row.get("tradable") or row.get("status") != "active":
                continue
            symbol = normalize_ticker(str(row["symbol"]))
            if symbol is None:
                continue  # punctuation no provider URL should carry
            index.append(
                SymbolMatch(
                    symbol=symbol,
                    name=clean_name(str(row.get("name") or symbol)),
                    exchange=str(row.get("exchange") or ""),
                )
            )
        except Exception:  # noqa: BLE001 - one bad row, not the list
            logger.debug("Skipped malformed Alpaca asset row", exc_info=True)
    _ASSET_INDEX = (payload, index)
    return index


# Converts Alpaca's snapshot JSON into a MarketSnapshot (None if invalid).
def _snapshot_from_payload(
    symbol: str, payload: Any, feed: str
) -> MarketSnapshot | None:
    if not isinstance(payload, dict):
        return None
    trade = payload.get("latestTrade") or {}
    quote = payload.get("latestQuote") or {}
    daily = payload.get("dailyBar") or {}
    previous = payload.get("prevDailyBar") or {}
    if not (trade or quote or daily):
        return None

    as_of = None
    for stamp in (trade.get("t"), quote.get("t"), daily.get("t")):
        if stamp:
            try:
                as_of = _parse_utc(stamp)
                break
            except ValueError:
                continue

    realtime, delay, coverage = _FEED_LABELS.get(
        feed, (False, 0, f"Alpaca '{feed}' feed (coverage unknown)")
    )
    return MarketSnapshot(
        ticker=symbol,
        price=_float_or_none(trade.get("p")),
        bid=_float_or_none(quote.get("bp")),
        ask=_float_or_none(quote.get("ap")),
        day_open=_float_or_none(daily.get("o")),
        day_high=_float_or_none(daily.get("h")),
        day_low=_float_or_none(daily.get("l")),
        day_volume=_float_or_none(daily.get("v")),
        prev_close=_float_or_none(previous.get("c")),
        day_close=_float_or_none(daily.get("c")),
        as_of=as_of,
        feed=feed,
        realtime=realtime,
        delay_minutes=delay,
        coverage=coverage,
    )


# A float from JSON, or None for missing / non-numeric values.
def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# Converts Alpaca's bar JSON rows into Bar objects, skipping bad rows.
def _to_bars(raw: list[dict]) -> list[Bar]:
    bars: list[Bar] = []
    for row in raw:
        try:
            bars.append(
                Bar(
                    ts=_parse_utc(row["t"]),
                    open=float(row["o"]),
                    high=float(row["h"]),
                    low=float(row["l"]),
                    close=float(row["c"]),
                    volume=float(row["v"]),
                )
            )
        except Exception:  # noqa: BLE001 - drop the bar, keep the series
            logger.debug("Skipped malformed Alpaca bar", exc_info=True)
    bars.sort(key=lambda b: b.ts)
    deduped: list[Bar] = []
    for bar in bars:
        if deduped and deduped[-1].ts == bar.ts:
            deduped[-1] = bar
        else:
            deduped.append(bar)
    return deduped


def _select_series(bars: list[Bar], limit: int) -> list[Bar]:
    """Full regular-hours session, plus enough earlier bars for the indicators.

    Two problems to solve at once. `opening_range()` takes the first N bars of
    the last bar's date, so the series must begin at the real 09:30 ET open --
    and Alpaca includes pre-market prints, so trimming to regular hours is what
    stops the 04:00 range masquerading as the opening range.
    """
    if not bars:
        return []

    # Walk back to the most recent overnight gap to find the latest session.
    split = 0
    for i in range(len(bars) - 1, 0, -1):
        if bars[i].ts - bars[i - 1].ts >= SESSION_GAP:
            split = i
            break

    while True:
        group = bars[split:]
        session = [b for b in group if b.ts >= session_open_utc(group[-1].ts)]
        if session or split == 0:
            break
        # Pre-market only (or a holiday): fall back to the previous session, so
        # an overnight poll sees yesterday's complete session.
        previous = 0
        for i in range(split - 1, 0, -1):
            if bars[i].ts - bars[i - 1].ts >= SESSION_GAP:
                previous = i
                break
        if previous == split:
            break
        split = previous

    if not session:
        return bars[-limit:] if limit > 0 else bars

    warmup = max(MIN_WARMUP_BARS, limit - len(session))
    earlier = bars[:split][-warmup:] if warmup > 0 else []
    return earlier + session


class UnusualWhalesOptionsFlow:
    """Unusual Whales options flow + insider filings.

    Out of scope for the provider-integration milestone. Left stubbed so the
    registry keeps selecting the mock while the credential is unset.

    Auth: Authorization: Bearer <token>
    """

    BASE_URL = "https://api.unusualwhales.com/api"

    # Stores the API key (this provider is a stub; see the class docstring).
    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    # Not implemented: options flow stays on the mock provider.
    async def get_unusual_flow(
        self, ticker: str, since: datetime
    ) -> list[OptionsFlowEvent]:
        raise ServiceNotWired(
            "UnusualWhalesOptionsFlow.get_unusual_flow is not implemented yet. "
            "Unset UNUSUAL_WHALES_API_KEY to fall back to the mock provider."
        )

    # Not implemented: insider trades come from SEC EDGAR instead.
    async def get_insider_transactions(
        self, ticker: str, since: datetime
    ) -> list[InsiderTransaction]:
        raise ServiceNotWired(
            "UnusualWhalesOptionsFlow.get_insider_transactions is not implemented yet. "
            "Unset UNUSUAL_WHALES_API_KEY to fall back to the mock provider."
        )


class FinnhubFundamentals:
    """Finnhub earnings.

    Calendar: GET https://finnhub.io/api/v1/calendar/earnings
    Auth:     X-Finnhub-Token header

    Uses the calendar rather than `/stock/earnings` because the latter carries
    no report timestamp -- only a fiscal-period end date, often weeks stale.
    Opening a 60-minute confirmation window stamped weeks in the past would be
    meaningless, and inventing a timestamp would be fabrication.

    The window is fetched WITHOUT a `symbol` filter and narrowed in Python.
    Measured against the live free tier: a per-symbol query returns only
    scheduled future rows, whose `epsActual` is always null, so it can never
    produce a surprise. The unfiltered window does carry actuals -- and because
    one response serves every watched ticker, it also costs one request per
    cache period instead of one per ticker.
    """

    BASE_URL = "https://finnhub.io/api/v1"
    CALENDAR_URL = f"{BASE_URL}/calendar/earnings"

    # Stores the API key and the default cache time.
    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._cache_ttl = 1800.0

    # Applies the cache time from the settings.
    def configure(self, *, cache_ttl: float) -> None:
        self._cache_ttl = cache_ttl

    # Shared, rate-limited HTTP client for Finnhub.
    def _http(self):
        return get_provider_http(
            "finnhub",
            headers={"X-Finnhub-Token": self._api_key},
            rate_per_sec=1.0,
        )

    # Reported earnings since `since`, with the actual vs estimated earnings
    # per share (the "surprise"). Returns [] if the plan cannot access it.
    async def get_earnings_surprises(
        self, ticker: str, since: datetime
    ) -> list[EarningsSurprise]:
        http = self._http()
        gated, _ = http.cached_negative(self.CALENDAR_URL)
        if gated:
            return []
        try:
            payload = await http.get_json(
                self.CALENDAR_URL,
                params={
                    "from": since.date().isoformat(),
                    "to": (datetime.now(timezone.utc) + timedelta(days=1))
                    .date()
                    .isoformat(),
                },
                ttl=self._cache_ttl,
            )
        except ProviderPremiumError as exc:
            # Stop re-probing an endpoint this key cannot use, and make the
            # degraded state visible at /health instead of silently empty.
            http.cache_negative(self.CALENDAR_URL, True, 3600.0)
            status.note("fundamentals", "finnhub (degraded: endpoint not entitled)")
            _warn_once("finnhub_premium", "Finnhub earnings not entitled: %s", exc)
            return []
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                "finnhub_earnings",
                "Finnhub earnings unavailable for %s (%s)",
                ticker,
                exc,
            )
            return []

        wanted = ticker.upper()
        results: list[EarningsSurprise] = []
        for row in (payload or {}).get("earningsCalendar") or []:
            if str(row.get("symbol", "")).upper() != wanted:
                continue
            surprise = _earnings_from_row(ticker, row)
            if surprise is not None:
                results.append(surprise)
        status.clear("fundamentals")
        return results

    COMPANY_NEWS_URL = f"{BASE_URL}/company-news"
    PROFILE_URL = f"{BASE_URL}/stock/profile2"

    async def _get(
        self, url: str, params: dict[str, Any], ttl: float, label: str, ticker: str
    ) -> Any:
        """GET that degrades to None and stops re-probing a gated endpoint."""
        http = self._http()
        gated, _ = http.cached_negative(url)
        if gated:
            return None
        try:
            return await http.get_json(url, params=params, ttl=ttl)
        except ProviderPremiumError as exc:
            http.cache_negative(url, True, 3600.0)
            _warn_once(
                f"finnhub_{label}_premium", "Finnhub %s not entitled: %s", label, exc
            )
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                f"finnhub_{label}",
                "Finnhub %s unavailable for %s (%s)",
                label,
                ticker,
                exc,
            )
        return None

    # Earnings reports scheduled in the next `days_ahead` days.
    async def get_upcoming_earnings(
        self, ticker: str, days_ahead: int
    ) -> list[ScheduledEarnings]:
        symbol = normalize_ticker(ticker)
        if symbol is None:
            return []
        today = datetime.now(timezone.utc).date()
        # Unlike surprises, a per-symbol query is exactly right here: on the free
        # tier it returns the scheduled future rows and nothing else.
        payload = await self._get(
            self.CALENDAR_URL,
            {
                "symbol": symbol,
                "from": today.isoformat(),
                "to": (today + timedelta(days=max(days_ahead, 0))).isoformat(),
            },
            self._cache_ttl,
            "earnings calendar",
            symbol,
        )
        results: list[ScheduledEarnings] = []
        rows = payload.get("earningsCalendar") if isinstance(payload, dict) else None
        for row in rows or []:
            try:
                if str(row.get("symbol", "")).upper() != symbol:
                    continue
                if row.get("epsActual") is not None:
                    continue  # already reported
                report_date = date.fromisoformat(str(row["date"]))
                if report_date < today:
                    continue
                year, quarter = row.get("year"), row.get("quarter")
                results.append(
                    ScheduledEarnings(
                        ticker=symbol,
                        report_date=report_date,
                        hour=str(row.get("hour") or "").strip().lower(),
                        period=f"{year}Q{quarter}" if year and quarter else "",
                        eps_estimate=_float_or_none(row.get("epsEstimate")),
                        revenue_estimate=_float_or_none(row.get("revenueEstimate")),
                    )
                )
            except Exception:  # noqa: BLE001 - one bad row, not the batch
                logger.debug("Skipped malformed Finnhub calendar row", exc_info=True)
        results.sort(key=lambda e: e.report_date)
        return results

    # Company-specific news from Finnhub since `since`.
    async def get_company_news(self, ticker: str, since: datetime) -> list[NewsItem]:
        symbol = normalize_ticker(ticker)
        if symbol is None:
            return []
        payload = await self._get(
            self.COMPANY_NEWS_URL,
            {
                "symbol": symbol,
                "from": since.date().isoformat(),
                "to": datetime.now(timezone.utc).date().isoformat(),
            },
            COMPANY_NEWS_CACHE_SECONDS,
            "company news",
            symbol,
        )
        items: list[NewsItem] = []
        for row in payload if isinstance(payload, list) else []:
            try:
                published = datetime.fromtimestamp(
                    int(row["datetime"]), tz=timezone.utc
                )
                headline = str(row.get("headline") or "").strip()
                # `from` has day granularity; trim to the exact `since`.
                if published < since or not headline:
                    continue
                items.append(
                    NewsItem(
                        ticker=symbol,
                        headline=headline,
                        body=_strip_html(str(row.get("summary") or ""))[
                            :_NEWS_BODY_LIMIT
                        ],
                        published_at=published,
                        url=row.get("url") or None,
                        source=str(row.get("source") or ""),
                    )
                )
            except Exception:  # noqa: BLE001
                logger.debug("Skipped malformed Finnhub news row", exc_info=True)
        items.sort(key=lambda n: n.published_at, reverse=True)
        return items[:_MAX_NEWS_ITEMS]

    MARKET_NEWS_URL = f"{BASE_URL}/news"

    # General market news (used by the Market News tab).
    async def get_market_news(self, limit: int) -> list[NewsItem]:
        payload = await self._get(
            self.MARKET_NEWS_URL,
            {"category": "general"},
            COMPANY_NEWS_CACHE_SECONDS,
            "market news",
            "market",
        )
        items: list[NewsItem] = []
        for row in payload if isinstance(payload, list) else []:
            try:
                headline = str(row.get("headline") or "").strip()
                if not headline:
                    continue
                items.append(
                    NewsItem(
                        ticker="",
                        headline=headline,
                        body=_strip_html(str(row.get("summary") or ""))[
                            :_NEWS_BODY_LIMIT
                        ],
                        published_at=datetime.fromtimestamp(
                            int(row["datetime"]), tz=timezone.utc
                        ),
                        url=row.get("url") or None,
                        source=str(row.get("source") or ""),
                    )
                )
            except Exception:  # noqa: BLE001
                logger.debug("Skipped malformed Finnhub market news row", exc_info=True)
        items.sort(key=lambda n: n.published_at, reverse=True)
        return items[: max(limit, 0)]

    # Company name, industry, market cap and similar facts.
    async def get_company_profile(self, ticker: str) -> CompanyProfile | None:
        symbol = normalize_ticker(ticker)
        if symbol is None:
            return None
        payload = await self._get(
            self.PROFILE_URL,
            {"symbol": symbol},
            PROFILE_CACHE_SECONDS,
            "profile",
            symbol,
        )
        # Finnhub answers an unknown symbol with 200 and `{}`.
        if not isinstance(payload, dict) or not payload.get("name"):
            return None
        return CompanyProfile(
            ticker=symbol,
            name=str(payload.get("name")),
            exchange=str(payload.get("exchange") or ""),
            industry=str(payload.get("finnhubIndustry") or ""),
            country=str(payload.get("country") or ""),
            currency=str(payload.get("currency") or ""),
            ipo=str(payload.get("ipo") or ""),
            market_cap_millions=_float_or_none(payload.get("marketCapitalization")),
            shares_outstanding_millions=_float_or_none(payload.get("shareOutstanding")),
            website=str(payload.get("weburl") or ""),
        )


# Converts one Finnhub earnings row into an EarningsSurprise, or None if
# the quarter has not been reported yet.
def _earnings_from_row(ticker: str, row: dict) -> EarningsSurprise | None:
    actual, estimate = row.get("epsActual"), row.get("epsEstimate")
    # A null estimate is the common case for a not-yet-reported quarter, and
    # `surprise_pct` would raise TypeError on it inside the catalyst mapper.
    if actual is None or estimate is None:
        return None
    try:
        actual_f, estimate_f = float(actual), float(estimate)
        reported_at = _report_time(row)
    except (TypeError, ValueError, KeyError):
        return None

    year, quarter = row.get("year"), row.get("quarter")
    period = f"{year}Q{quarter}" if year and quarter else str(row.get("date", ""))
    return EarningsSurprise(
        ticker=ticker.upper(),
        period=period,
        eps_actual=actual_f,
        eps_estimate=estimate_f,
        reported_at=reported_at,
    )


def _report_time(row: dict) -> datetime:
    """Approximate the release time from the calendar's `hour` field.

    Derived from a real report date, not invented: Finnhub gives the session
    half rather than a timestamp.
    """
    day = _parse_utc(f"{row['date']}T12:00:00Z")
    hour = (row.get("hour") or "").strip().lower()
    if hour == "bmo":
        return session_open_utc(day)
    if hour == "amc":
        return rth_close_utc(day) + timedelta(minutes=5)
    return session_open_utc(day) + timedelta(hours=3)


class SecEdgarFilings:
    """SEC EDGAR Form 4 and 8-K.

    No API key; SEC requires a descriptive User-Agent on every request and
    rate-limits to ~10 requests/second.
    """

    BASE_URL = "https://data.sec.gov"
    TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
    SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
    ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{doc}"

    # Open-market purchases and sales only. Real Form 4 traffic is dominated by
    # option exercises (M), tax withholding (F) and grants (A); reporting those
    # as insider buying or selling would misrepresent what the filing means.
    PURCHASE_CODE = "P"
    SALE_CODE = "S"

    # Stores the required SEC User-Agent and cache lifetimes.
    def __init__(self, user_agent: str) -> None:
        self._user_agent = user_agent
        self._tickers_ttl = 86400.0
        self._submissions_ttl = 900.0
        self._document_ttl = 604800.0

    # Applies the submissions cache time from the settings.
    def configure(self, *, submissions_ttl: float) -> None:
        self._submissions_ttl = submissions_ttl

    # Shared HTTP client for SEC EDGAR (sends the contact User-Agent and stays
    # well under the SEC's 10-requests-per-second limit).
    def _http(self):
        return get_provider_http(
            "sec_edgar",
            headers={
                "User-Agent": self._user_agent,
                "Accept-Encoding": "gzip, deflate",
            },
            # Fair-access ceiling is 10/s per IP across every process we run,
            # so leave headroom rather than racing it.
            rate_per_sec=8.0,
        )

    async def _cik(self, ticker: str) -> str | None:
        """CIK for a ticker, or the CIK itself when given digits.

        SEC writes class shares with a dash ("BRK-B") where Alpaca uses a dot.
        """
        raw = (ticker or "").strip()
        if raw.isdigit() and len(raw) <= 10:
            return raw.zfill(10)
        symbol = normalize_ticker(raw)
        if symbol is None:
            return None
        wanted = symbol.replace(".", "-")
        payload = await self._http().get_json(self.TICKERS_URL, ttl=self._tickers_ttl)
        for row in (payload or {}).values():
            if str(row.get("ticker", "")).upper().replace(".", "-") == wanted:
                return str(row["cik_str"]).zfill(10)
        return None

    # The company's recent filings index (CIK number plus filing rows).
    async def _recent(self, ticker: str) -> tuple[str, list[dict]]:
        cik = await self._cik(ticker)
        if cik is None:
            return "", []
        payload = await self._http().get_json(
            self.SUBMISSIONS_URL.format(cik=cik), ttl=self._submissions_ttl
        )
        recent = ((payload or {}).get("filings") or {}).get("recent") or {}
        company = str((payload or {}).get("name") or "")
        forms = recent.get("form") or []
        rows: list[dict] = []
        for i in range(len(forms)):
            row = {
                key: values[i]
                for key, values in recent.items()
                if isinstance(values, list) and i < len(values)
            }
            row["_company"] = company
            rows.append(row)
        return cik, rows

    # When a filing was accepted by the SEC, as a UTC datetime.
    @staticmethod
    def _filed_at(row: dict) -> datetime | None:
        # Acceptance time is immutable, which is what dedup wants.
        raw = row.get("acceptanceDateTime") or row.get("filingDate")
        if not raw:
            return None
        try:
            return _parse_utc(raw if "T" in str(raw) else f"{raw}T00:00:00Z")
        except ValueError:
            return None

    # Form 4 insider transactions filed since `since`, parsed from the XML.
    async def get_form4(self, ticker: str, since: datetime) -> list[InsiderTransaction]:
        try:
            cik, rows = await self._recent(ticker)
            if not cik:
                return []
            candidates = []
            for row in rows:
                # 4/A amendments restate an earlier filing under a new accession
                # number, so including them would double-alert.
                if row.get("form") != "4":
                    continue
                filed_at = self._filed_at(row)
                if filed_at is None or filed_at < since:
                    continue
                candidates.append((filed_at, row))
            candidates.sort(key=lambda pair: pair[0], reverse=True)

            results: list[InsiderTransaction] = []
            for filed_at, row in candidates[:_MAX_FORM4_DOCS]:
                try:
                    txn = await self._parse_form4(ticker, cik, filed_at, row)
                except Exception:  # noqa: BLE001 - one filing, not the batch
                    logger.debug("Skipped unparseable Form 4", exc_info=True)
                    continue
                if txn is not None:
                    results.append(txn)
            return results
        except Exception as exc:  # noqa: BLE001
            _warn_once("sec_form4", "SEC Form 4 unavailable for %s (%s)", ticker, exc)
            return []

    # Downloads and parses one Form 4 XML document into an InsiderTransaction.
    async def _parse_form4(
        self, ticker: str, cik: str, filed_at: datetime, row: dict
    ) -> InsiderTransaction | None:
        accession = str(row.get("accessionNumber") or "")
        primary = str(row.get("primaryDocument") or "")
        # `primaryDocument` is often an XSL *renderer* path such as
        # "xslF345X06/form4.xml", which serves HTML. The raw XML sits beside it.
        doc = primary.rsplit("/", 1)[-1]
        if not doc.endswith(".xml") or not accession:
            return None

        xml = await self._http().get_text(
            self.ARCHIVE_URL.format(
                cik=int(cik), accession=accession.replace("-", ""), doc=doc
            ),
            ttl=self._document_ttl,
        )
        root = ET.fromstring(xml)

        names = [
            (el.text or "").strip()
            for el in root.iter()
            if _tag(el) == "rptOwnerName" and (el.text or "").strip()
        ]
        insider_name = "; ".join(names)[:120] or "Unknown insider"

        purchases, sales = 0.0, 0.0
        for txn in [el for el in root.iter() if _tag(el) == "nonDerivativeTransaction"]:
            code = _value(txn, "transactionCode")
            if code not in (self.PURCHASE_CODE, self.SALE_CODE):
                continue
            shares = _number(_value(txn, "transactionShares"))
            price = _number(_value(txn, "transactionPricePerShare"))
            if shares is None or price is None:
                # A footnote reference in place of a price is legal and common.
                continue
            if code == self.PURCHASE_CODE:
                purchases += shares * price
            else:
                sales += shares * price

        is_purchase = purchases > 0
        value_usd = purchases if is_purchase else sales
        if value_usd <= 0:
            return None

        return InsiderTransaction(
            ticker=ticker.upper(),
            insider_name=insider_name,
            is_purchase=is_purchase,
            value_usd=round(value_usd, 2),
            filed_at=filed_at,
            accession_no=accession,
        )

    # 8-K "current report" filings (major company events) since `since`.
    async def get_8k(self, ticker: str, since: datetime) -> list[FilingEvent]:
        return await self.get_filings(ticker, since, ("8-K",))

    async def get_filings(
        self, ticker: str, since: datetime, forms: tuple[str, ...]
    ) -> list[FilingEvent]:
        """Index entries for the requested form types, newest first.

        Exact form match: "10-K" does not include "10-K/A". Ask for the
        amendment explicitly if it is wanted.
        """
        wanted = {f.strip().upper() for f in forms if f.strip()}
        try:
            cik, rows = await self._recent(ticker)
            if not cik or not wanted:
                return []
            events: list[FilingEvent] = []
            for row in rows:
                form = str(row.get("form") or "").upper()
                if form not in wanted:
                    continue
                try:
                    event = self._filing_event(ticker, cik, form, row, since)
                except Exception:  # noqa: BLE001 - one row, not the batch
                    logger.debug("Skipped malformed SEC index row", exc_info=True)
                    continue
                if event is not None:
                    events.append(event)
            events.sort(key=lambda e: e.filed_at, reverse=True)
            return events
        except Exception as exc:  # noqa: BLE001
            _warn_once(
                "sec_filings", "SEC filings unavailable for %s (%s)", ticker, exc
            )
            return []

    # Converts one filings-index row into a FilingEvent, or None if it is too
    # old or malformed.
    def _filing_event(
        self, ticker: str, cik: str, form: str, row: dict, since: datetime
    ) -> FilingEvent | None:
        filed_at = self._filed_at(row)
        if filed_at is None or filed_at < since:
            return None
        accession = str(row.get("accessionNumber") or "")
        if not accession:
            return None
        items = tuple(
            part.strip()
            for part in str(row.get("items") or "").split(",")
            if part.strip()
        )
        report_date = str(row.get("reportDate") or "")
        primary = str(row.get("primaryDocument") or "")
        if form == "8-K":
            # Raw document, not an XSL renderer path; see `_parse_form4`.
            primary = primary.rsplit("/", 1)[-1]
        return FilingEvent(
            ticker=ticker.strip().upper(),
            form=form,
            items=items,
            summary=_filing_summary(form, items, report_date),
            filed_at=filed_at,
            accession_no=accession,
            url=self.ARCHIVE_URL.format(
                cik=int(cik), accession=accession.replace("-", ""), doc=primary
            )
            if primary
            else None,
            report_date=report_date,
            company=str(row.get("_company") or ""),
        )

    async def get_form4_details(self, filing: FilingEvent) -> Form4Detail | None:
        """Parse a Form 4 into plain-language transactions.

        SEC's `primaryDocument` often points at an XSL renderer
        (".../xslF345X06/form4.xml") that serves HTML; the raw XML sits one
        directory up, which is what is parsed here.
        """
        if filing.form.split("/")[0] != "4" or not filing.url:
            return None
        head, _, doc = filing.url.rpartition("/")
        if head.rsplit("/", 1)[-1].lower().startswith("xsl"):
            head = head.rsplit("/", 1)[0]
        try:
            xml = await self._http().get_text(f"{head}/{doc}", ttl=self._document_ttl)
            return parse_form4_details(xml)
        except Exception as exc:  # noqa: BLE001
            logger.debug(
                "Form 4 details unavailable for %s: %s", filing.accession_no, exc
            )
            return None


_FORM_TITLES = {
    "10-K": "10-K annual report",
    "10-Q": "10-Q quarterly report",
    "4": "Form 4 insider ownership change",
    "S-1": "S-1 registration of new shares (often an IPO)",
    "S-3": "S-3 registration of shares for future sale",
    "SC 13D": "13D report: an investor owns more than 5% and may seek influence",
    "SC 13G": "13G report: a passive investor owns more than 5%",
    "SCHEDULE 13D": "13D report: an investor owns more than 5% and may seek influence",
    "SCHEDULE 13G": "13G report: a passive investor owns more than 5%",
}

# SEC Form 4 transaction codes, in plain words, grouped by what they mean.
_FORM4_CODES: dict[str, tuple[str, str]] = {
    "P": ("open_market_purchase", "Bought shares on the open market"),
    "S": ("open_market_sale", "Sold shares on the open market"),
    "A": ("compensation", "Received shares as compensation (a grant or award)"),
    "M": ("exercise", "Exercised options or converted a derivative"),
    "X": ("exercise", "Exercised options"),
    "C": ("exercise", "Converted a derivative security"),
    "F": ("tax_withholding", "Shares withheld to pay taxes (not a market sale)"),
    "G": ("gift", "Gave or received shares as a gift"),
    "D": ("other", "Returned shares to the company"),
    "J": ("other", "Other transaction"),
}


# The insider's role from a Form 4, e.g. "Director" or "CEO".
def _role(root: ET.Element) -> str:
    roles = []
    for rel in (el for el in root.iter() if _tag(el) == "reportingOwnerRelationship"):
        flags = {_tag(c): (c.text or "").strip().lower() for c in rel}
        title = next(
            ((c.text or "").strip() for c in rel if _tag(c) == "officerTitle"), ""
        )
        if flags.get("isOfficer") in ("1", "true") and title:
            # SEC stores titles in any case ("evp, general counsel").
            roles.append(title[0].upper() + title[1:])
        elif flags.get("isOfficer") in ("1", "true"):
            roles.append("Officer")
        if flags.get("isDirector") in ("1", "true"):
            roles.append("Director")
        if flags.get("isTenPercentOwner") in ("1", "true"):
            roles.append("10% owner")
    return ", ".join(dict.fromkeys(roles)) or "Insider"


def parse_form4_details(xml: str) -> Form4Detail:
    """Every transaction in a Form 4, labelled by what it is.

    Open-market purchases and sales are distinguished from compensation,
    option exercises, tax withholding and gifts. A sale is described, never
    labelled bearish: insiders sell for many personal reasons.
    """
    root = ET.fromstring(xml)
    names = [
        (el.text or "").strip()
        for el in root.iter()
        if _tag(el) == "rptOwnerName" and (el.text or "").strip()
    ]
    owner = "; ".join(names)[:120] or "Unknown insider"
    trades: list[InsiderTrade] = []
    for table_tag, derivative in (
        ("nonDerivativeTransaction", False),
        ("derivativeTransaction", True),
    ):
        for txn in (el for el in root.iter() if _tag(el) == table_tag):
            code = (_value(txn, "transactionCode") or "").upper()
            kind, label = _FORM4_CODES.get(code, ("other", f"Transaction code {code}"))
            ad = (_value(txn, "transactionAcquiredDisposedCode") or "").upper()
            trades.append(
                InsiderTrade(
                    code=code,
                    kind=kind,
                    label=label,
                    shares=_number(_value(txn, "transactionShares")),
                    price=_number(_value(txn, "transactionPricePerShare")),
                    acquired=True if ad == "A" else False if ad == "D" else None,
                    derivative=derivative,
                )
            )
    return Form4Detail(
        owner=owner,
        role=_role(root),
        trades=tuple(trades),
        summary=_form4_summary(owner, _role(root), trades),
    )


# One-sentence plain-English summary of a Form 4, e.g. "Jane Doe (CFO)
# bought 1,000 shares on the open market".
def _form4_summary(owner: str, role: str, trades: list[InsiderTrade]) -> str:
    if not trades:
        return f"{owner} ({role}) filed a Form 4 with no listed transactions."
    parts: list[str] = []
    order = (
        "open_market_purchase",
        "open_market_sale",
        "compensation",
        "exercise",
        "tax_withholding",
        "gift",
        "other",
    )
    verbs = {
        "open_market_purchase": "bought {s} shares on the open market",
        "open_market_sale": "sold {s} shares on the open market",
        "compensation": "received {s} shares as compensation",
        "exercise": "exercised or converted {s} options/derivatives",
        "tax_withholding": "had {s} shares withheld to pay taxes",
        "gift": "gave or received {s} shares as a gift",
        "other": "reported {s} shares in other transactions",
    }
    for kind in order:
        group = [t for t in trades if t.kind == kind]
        if not group:
            continue
        shares = sum(t.shares or 0 for t in group)
        text = verbs[kind].format(s=f"{shares:,.0f}")
        if kind == "gift" and all(t.acquired is False for t in group):
            text = f"gave {shares:,.0f} shares as a gift"
        elif kind == "gift" and all(t.acquired is True for t in group):
            text = f"received {shares:,.0f} shares as a gift"
        values = [t.value_usd for t in group if t.value_usd]
        if kind.startswith("open_market") and values:
            text += f" (about ${sum(values):,.0f})"
        parts.append(text)
    summary = f"{owner} ({role}) " + "; ".join(parts) + "."
    if any(t.kind == "open_market_sale" for t in trades):
        summary += (
            " Insider sales are common for personal reasons such as taxes or "
            "diversification, so a sale is not necessarily a negative signal."
        )
    return summary


# Plain-English description of a filing (8-K items are described in
# detail; other forms by their title).
def _filing_summary(form: str, items: tuple[str, ...], report_date: str) -> str:
    if form == "8-K":
        return describe(items)
    base, _, amendment = form.partition("/")
    title = _FORM_TITLES.get(base, f"{base} filing")
    if amendment:
        title += " (amendment)"
    if report_date:
        title += f" for the period ending {report_date}"
    return title


def _tag(element: ET.Element) -> str:
    """Local tag name. Form 4 documents are namespace-free today, but cheap."""
    return element.tag.rpartition("}")[2]


def _value(parent: ET.Element, name: str) -> str | None:
    """Read `<name><value>X</value></name>`, or `<name>X</name>`."""
    for element in parent.iter():
        if _tag(element) != name:
            continue
        for child in element:
            if _tag(child) == "value":
                return (child.text or "").strip()
        return (element.text or "").strip() or None
    return None


# Parses a number from Form 4 XML text, tolerating commas and "$".
def _number(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw.replace(",", "").replace("$", ""))
    except ValueError:
        return None
