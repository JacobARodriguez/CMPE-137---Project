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
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any

from app.domain import Bar
from app.services import status
from app.services.base import (
    EarningsSurprise,
    FilingEvent,
    InsiderTransaction,
    NewsItem,
    OptionsFlowEvent,
    ProviderPremiumError,
    ServiceNotWired,
)
from app.services.http import get_provider_http
from app.services.market_calendar import rth_close_utc, session_open_utc
from app.services.sec_items import describe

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

_warned: set[str] = set()


def _warn_once(key: str, message: str, *args: Any) -> None:
    """First failure is an error with remediation; the rest are warnings."""
    if key not in _warned:
        _warned.add(key)
        logger.error(message, *args)
    else:
        logger.warning(message, *args)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def text(self) -> str:
        return " ".join("".join(self._parts).split())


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
    NEWS_URL = "https://data.alpaca.markets/v1beta1/news"

    def __init__(self, api_key: str, api_secret: str) -> None:
        self._api_key = api_key
        self._api_secret = api_secret
        self._feed = "iex"
        self._delay_minutes = 16
        self._cache_ttl = 55.0

    def configure(self, *, feed: str, delay_minutes: int, cache_ttl: float) -> None:
        self._feed = feed
        self._delay_minutes = delay_minutes
        self._cache_ttl = cache_ttl

    def _http(self):
        return get_provider_http(
            "alpaca",
            headers={
                "APCA-API-KEY-ID": self._api_key,
                "APCA-API-SECRET-KEY": self._api_secret,
            },
            rate_per_sec=3.0,
        )

    async def get_bars(self, ticker: str, limit: int) -> list[Bar]:
        try:
            now = datetime.now(timezone.utc)
            # The free Basic plan withholds the most recent 15 minutes; asking
            # for it is a 403, not an empty result.
            end = now - timedelta(minutes=self._delay_minutes)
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

    async def get_news(self, ticker: str, since: datetime) -> list[NewsItem]:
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

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def get_unusual_flow(
        self, ticker: str, since: datetime
    ) -> list[OptionsFlowEvent]:
        raise ServiceNotWired(
            "UnusualWhalesOptionsFlow.get_unusual_flow is not implemented yet. "
            "Unset UNUSUAL_WHALES_API_KEY to fall back to the mock provider."
        )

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

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._cache_ttl = 1800.0

    def configure(self, *, cache_ttl: float) -> None:
        self._cache_ttl = cache_ttl

    def _http(self):
        return get_provider_http(
            "finnhub",
            headers={"X-Finnhub-Token": self._api_key},
            rate_per_sec=1.0,
        )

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

    def __init__(self, user_agent: str) -> None:
        self._user_agent = user_agent
        self._tickers_ttl = 86400.0
        self._submissions_ttl = 900.0
        self._document_ttl = 604800.0

    def configure(self, *, submissions_ttl: float) -> None:
        self._submissions_ttl = submissions_ttl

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
        payload = await self._http().get_json(self.TICKERS_URL, ttl=self._tickers_ttl)
        for row in (payload or {}).values():
            if str(row.get("ticker", "")).upper() == ticker.upper():
                return str(row["cik_str"]).zfill(10)
        return None

    async def _recent(self, ticker: str) -> tuple[str, list[dict]]:
        cik = await self._cik(ticker)
        if cik is None:
            return "", []
        payload = await self._http().get_json(
            self.SUBMISSIONS_URL.format(cik=cik), ttl=self._submissions_ttl
        )
        recent = ((payload or {}).get("filings") or {}).get("recent") or {}
        forms = recent.get("form") or []
        rows: list[dict] = []
        for i in range(len(forms)):
            rows.append(
                {
                    key: values[i]
                    for key, values in recent.items()
                    if isinstance(values, list) and i < len(values)
                }
            )
        return cik, rows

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

    async def get_8k(self, ticker: str, since: datetime) -> list[FilingEvent]:
        try:
            cik, rows = await self._recent(ticker)
            if not cik:
                return []
            events: list[FilingEvent] = []
            for row in rows:
                if row.get("form") != "8-K":
                    continue
                filed_at = self._filed_at(row)
                if filed_at is None or filed_at < since:
                    continue
                accession = str(row.get("accessionNumber") or "")
                if not accession:
                    continue
                items = tuple(
                    part.strip()
                    for part in str(row.get("items") or "").split(",")
                    if part.strip()
                )
                primary = str(row.get("primaryDocument") or "").rsplit("/", 1)[-1]
                events.append(
                    FilingEvent(
                        ticker=ticker.upper(),
                        form="8-K",
                        items=items,
                        summary=describe(items),
                        filed_at=filed_at,
                        accession_no=accession,
                        url=self.ARCHIVE_URL.format(
                            cik=int(cik),
                            accession=accession.replace("-", ""),
                            doc=primary,
                        )
                        if primary
                        else None,
                    )
                )
            return events
        except Exception as exc:  # noqa: BLE001
            _warn_once("sec_8k", "SEC 8-K unavailable for %s (%s)", ticker, exc)
            return []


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


def _number(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw.replace(",", "").replace("$", ""))
    except ValueError:
        return None
