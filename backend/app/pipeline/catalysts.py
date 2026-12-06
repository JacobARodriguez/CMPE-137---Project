"""Stages 1-3 of the pipeline: ingest, score materiality, tag the catalyst.

Ingest fans out across every provider for ONE ticker, once. The result is a set
of tagged catalysts, each with a direction, a normalised magnitude, and an open
confirmation window.

Materiality scoring applies to text catalysts only. Numeric catalysts carry
their own magnitude:

    EPS surprise %      -> magnitude from the size of the beat/miss
    insider $ value     -> magnitude from the dollar amount
    options premium $   -> magnitude from the premium
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from datetime import datetime

from app.catalyst_identity import event_key
from app.domain import (
    WINDOW_DURATIONS,
    Catalyst,
    CatalystSource,
    CatalystType,
    Direction,
    utcnow,
)
from app.services.base import (
    EarningsSurprise,
    FilingEvent,
    InsiderTransaction,
    MaterialityScorer,
    NewsItem,
    OptionsFlowEvent,
)
from app.services.registry import ServiceBundle
from app.services.sec_items import weight as item_weight

logger = logging.getLogger(__name__)

# Saturation points for normalising raw numbers into a 0..1 magnitude. Above
# these, magnitude is 1.0 -- a $10M options sweep is not meaningfully "more
# confirming" than a $2M one for our purposes.
EPS_SURPRISE_SATURATION_PCT = 25.0
INSIDER_VALUE_SATURATION_USD = 2_000_000.0
OPTIONS_PREMIUM_SATURATION_USD = 1_000_000.0

# Text catalysts below this materiality are dropped rather than opening a window.
MIN_MATERIALITY = 0.25


# Scales a raw size into 0..1 (e.g. a surprise of half the ceiling -> 0.5).
def _saturate(value: float, ceiling: float) -> float:
    if ceiling <= 0:
        return 0.0
    return round(min(abs(value) / ceiling, 1.0), 4)


# When this catalyst's confirmation window closes (30 min for options flow,
# 60 for earnings, 90 for news, 120 for 8-Ks, 24 h for insider trades).
def _window_for(catalyst_type: CatalystType, start: datetime) -> datetime:
    return start + WINDOW_DURATIONS[catalyst_type]


# Earnings beat -> bullish catalyst, miss -> bearish; magnitude grows with
# the size of the surprise.
def catalyst_from_earnings(surprise: EarningsSurprise) -> Catalyst:
    pct = surprise.surprise_pct
    direction = Direction.BULLISH if pct >= 0 else Direction.BEARISH
    now = utcnow()
    return Catalyst(
        ticker=surprise.ticker,
        id=event_key("finnhub", surprise.ticker, "earnings", asdict(surprise)),
        type=CatalystType.EARNINGS_SURPRISE,
        source=CatalystSource.FINNHUB,
        direction=direction,
        magnitude=_saturate(pct, EPS_SURPRISE_SATURATION_PCT),
        detected_at=now,
        window_expires_at=_window_for(CatalystType.EARNINGS_SURPRISE, now),
        headline=(
            f"{surprise.ticker} {surprise.period} EPS "
            f"{'beat' if pct >= 0 else 'missed'} by {abs(pct):.1f}% "
            f"({surprise.eps_actual:.2f} vs {surprise.eps_estimate:.2f} est)"
        ),
        payload={
            "eps_actual": surprise.eps_actual,
            "eps_estimate": surprise.eps_estimate,
            "surprise_pct": round(pct, 2),
            "period": surprise.period,
        },
    )


# Insider buy -> bullish, insider sell -> bearish; magnitude grows with
# the dollar value of the trade.
def catalyst_from_insider(txn: InsiderTransaction, source: CatalystSource) -> Catalyst:
    catalyst_type = (
        CatalystType.INSIDER_BUY if txn.is_purchase else CatalystType.INSIDER_SELL
    )
    direction = Direction.BULLISH if txn.is_purchase else Direction.BEARISH
    now = utcnow()
    return Catalyst(
        ticker=txn.ticker,
        id=event_key(source.value, txn.ticker, "insider", asdict(txn)),
        type=catalyst_type,
        source=source,
        direction=direction,
        magnitude=_saturate(txn.value_usd, INSIDER_VALUE_SATURATION_USD),
        detected_at=now,
        window_expires_at=_window_for(catalyst_type, now),
        headline=(
            f"{txn.insider_name} {'bought' if txn.is_purchase else 'sold'} "
            f"${txn.value_usd:,.0f} of {txn.ticker}"
        ),
        payload={
            "insider_name": txn.insider_name,
            "value_usd": round(txn.value_usd, 2),
            "is_purchase": txn.is_purchase,
        },
    )


# Unusual options trade -> catalyst in the direction of the bet.
def catalyst_from_options_flow(event: OptionsFlowEvent) -> Catalyst:
    now = utcnow()
    return Catalyst(
        ticker=event.ticker,
        id=event_key("unusual_whales", event.ticker, "options", asdict(event)),
        type=CatalystType.OPTIONS_FLOW,
        source=CatalystSource.UNUSUAL_WHALES,
        direction=event.direction,
        magnitude=_saturate(event.premium_usd, OPTIONS_PREMIUM_SATURATION_USD),
        detected_at=now,
        window_expires_at=_window_for(CatalystType.OPTIONS_FLOW, now),
        headline=(
            f"${event.premium_usd:,.0f} {event.direction.value} options premium "
            f"in {event.contract}"
        ),
        payload={
            "premium_usd": round(event.premium_usd, 2),
            "contract": event.contract,
        },
    )


async def catalyst_from_filing(
    filing: FilingEvent, scorer: MaterialityScorer
) -> Catalyst | None:
    """Tag an SEC 8-K, or drop it if the item codes score as immaterial.

    Attributed to SEC_EDGAR rather than being routed through the news path:
    the alert payload records where a catalyst came from, and labelling an
    sec.gov document as Alpaca-sourced would be a lie the dashboard repeats.
    """
    assessment = await scorer.score(
        filing.ticker, f"{filing.form} filing. {filing.summary}"
    )
    # Materiality comes from the item code, which is a structured fact: a 1.03
    # is a bankruptcy regardless of how its title is worded, and a keyword
    # heuristic over that title scores every 8-K identically. The scorer is
    # still what supplies direction, which item codes do not carry.
    materiality = max(item_weight(filing.items), assessment.score)
    if materiality < MIN_MATERIALITY:
        logger.debug(
            "Dropping immaterial %s for %s (score %.2f)",
            filing.form,
            filing.ticker,
            materiality,
        )
        return None

    now = utcnow()
    return Catalyst(
        ticker=filing.ticker,
        # The accession number is SEC's own immutable filing identifier, so it
        # is a stronger key than any hash of the filing's contents.
        id=event_key("sec_edgar", filing.ticker, "filing", filing.accession_no),
        type=CatalystType.FILING_8K,
        source=CatalystSource.SEC_EDGAR,
        direction=assessment.direction,
        magnitude=materiality,
        materiality=materiality,
        detected_at=now,
        window_expires_at=_window_for(CatalystType.FILING_8K, now),
        headline=f"{filing.ticker} filed an {filing.summary}",
        payload={
            "accession_no": filing.accession_no,
            "items": list(filing.items),
            "url": filing.url,
            "rationale": assessment.rationale,
            "filed_at": filing.filed_at.isoformat(),
        },
    )


async def catalyst_from_news(
    item: NewsItem, scorer: MaterialityScorer
) -> Catalyst | None:
    """Score a text catalyst and tag it, or drop it if immaterial."""
    assessment = await scorer.score(item.ticker, f"{item.headline}\n\n{item.body}")
    if assessment.score < MIN_MATERIALITY:
        logger.debug(
            "Dropping immaterial news for %s (score %.2f)",
            item.ticker,
            assessment.score,
        )
        return None

    now = utcnow()
    catalyst_type = (
        CatalystType.FILING_8K if "8-k" in item.body.lower() else CatalystType.NEWS
    )
    return Catalyst(
        ticker=item.ticker,
        id=event_key(
            "alpaca", item.ticker, "news", item.url, item.published_at, item.headline
        ),
        type=catalyst_type,
        source=CatalystSource.ALPACA,
        direction=assessment.direction,
        magnitude=assessment.score,
        materiality=assessment.score,
        detected_at=now,
        window_expires_at=_window_for(catalyst_type, now),
        headline=item.headline,
        payload={
            "url": item.url,
            "rationale": assessment.rationale,
            "published_at": item.published_at.isoformat(),
        },
    )


async def detect_catalysts(
    ticker: str, services: ServiceBundle, since: datetime
) -> list[Catalyst]:
    """Run every detector for one ticker, once.

    This is called once per ticker per poll and its output is shared across all
    users watching that ticker -- see `app.pipeline.runner`.
    """
    news, flow, insiders, earnings, form4, filings_8k = await asyncio.gather(
        services.market_data.get_news(ticker, since),
        services.options_flow.get_unusual_flow(ticker, since),
        services.options_flow.get_insider_transactions(ticker, since),
        services.fundamentals.get_earnings_surprises(ticker, since),
        services.filings.get_form4(ticker, since),
        services.filings.get_8k(ticker, since),
        return_exceptions=True,
    )

    # A provider's result, or [] if that provider raised an error.
    def _ok(result, label: str) -> list:
        if isinstance(result, BaseException):
            # One provider failing must not lose the others' catalysts.
            logger.warning("Provider %s failed for %s: %s", label, ticker, result)
            return []
        return result

    catalysts: list[Catalyst] = []

    def _map(items: list, label: str, build) -> None:
        """Map provider records to catalysts, one failure at a time.

        The gather above guards the *fetches*; this guards the *mappings*. A
        single malformed record would otherwise raise out of this coroutine and
        cost the ticker its entire cycle.
        """
        for item in items:
            try:
                built = build(item)
            except Exception:  # noqa: BLE001 - skip the record, keep the batch
                logger.warning(
                    "Skipped malformed %s record for %s", label, ticker, exc_info=True
                )
                continue
            if built is not None:
                catalysts.append(built)

    _map(_ok(earnings, "fundamentals"), "earnings", catalyst_from_earnings)
    _map(_ok(flow, "options_flow"), "options flow", catalyst_from_options_flow)
    _map(
        _ok(insiders, "insider"),
        "insider",
        lambda txn: catalyst_from_insider(txn, CatalystSource.UNUSUAL_WHALES),
    )
    _map(
        _ok(form4, "filings"),
        "Form 4",
        lambda txn: catalyst_from_insider(txn, CatalystSource.SEC_EDGAR),
    )
    for filing in _ok(filings_8k, "filings_8k"):
        try:
            scored = await catalyst_from_filing(filing, services.materiality)
        except Exception:  # noqa: BLE001
            logger.warning("Skipped malformed 8-K record for %s", ticker, exc_info=True)
            continue
        if scored is not None:
            catalysts.append(scored)

    for item in _ok(news, "news"):
        try:
            scored = await catalyst_from_news(item, services.materiality)
        except Exception:  # noqa: BLE001
            logger.warning(
                "Skipped malformed news record for %s", ticker, exc_info=True
            )
            continue
        if scored is not None:
            catalysts.append(scored)

    return catalysts
