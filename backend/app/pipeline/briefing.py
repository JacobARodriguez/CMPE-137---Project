"""Daily briefing and "Needs attention" items, built from structured data only.

Deterministic templates, no language model: every sentence states a number
that is in the inputs, and a sentence is skipped when its data is missing, so
nothing is ever invented.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.pipeline.market_overview import Indicator
from app.pipeline.outlook import HORIZON_DEFINITIONS, TickerOutlook
from app.services.base import FilingEvent

BIG_MOVE_PCT = 4.0
HUGE_MOVE_PCT = 7.0
UNUSUAL_VOLUME = 2.0
EARNINGS_SOON_DAYS = 7
SECTOR_MOVE_PCT = 1.5

_FILING_TITLES = {
    "8-K": "reported a major company event (8-K)",
    "4": "filed an insider trade report (Form 4)",
    "10-Q": "filed its quarterly report (10-Q)",
    "10-K": "filed its annual report (10-K)",
    "S-1": "filed a registration statement (S-1)",
    "S-3": "filed a registration statement (S-3)",
    "SC 13D": "has a new 5%+ owner filing (13D)",
    "SC 13G": "has a new 5%+ owner filing (13G)",
}


# One "Needs attention" item. `id` stays the same across refreshes so the
# same event is never listed twice.
@dataclass(frozen=True, slots=True)
class AttentionItem:
    id: str  # stable, for de-duplication and "seen" tracking
    kind: str
    severity: int  # 3 high, 2 medium, 1 low
    ticker: str
    title: str
    detail: str
    at: datetime | None
    link_kind: str  # "stock" | "filing" | "news"
    url: str | None = None


# The briefing sentences together with the attention items.
@dataclass(frozen=True, slots=True)
class Briefing:
    sentences: list[str]
    attention: list[AttentionItem]


# Formats a percentage without its sign, e.g. -4.2 -> "4.2%".
def _pct(value: float) -> str:
    return f"{abs(value):.1f}%"


# Joins words naturally: ["A"], ["A and B"], ["A, B and C"].
def _list(words: list[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


# Builds the "Needs attention" list from each stock's outlook and recent
# filings: big moves (4%+), unusual volume (2x+), direction flips since the
# last session, conflicting evidence, clusters of headlines, earnings within
# 7 days, missing data and new filings. Sorted by severity, then recency.
def attention_items(
    outlooks: dict[str, TickerOutlook],
    *,
    previous: dict[tuple[str, str], str],
    filings: dict[str, list[FilingEvent]],
    failed: list[str],
    today: date,
) -> list[AttentionItem]:
    items: list[AttentionItem] = []
    for ticker, o in outlooks.items():
        if o.change_pct is not None and abs(o.change_pct) >= BIG_MOVE_PCT:
            verb = "rose" if o.change_pct > 0 else "fell"
            items.append(
                AttentionItem(
                    f"move:{ticker}:{o.session_date}",
                    "price_move",
                    3 if abs(o.change_pct) >= HUGE_MOVE_PCT else 2,
                    ticker,
                    f"{ticker} {verb} {_pct(o.change_pct)}",
                    f"{ticker} {verb} {_pct(o.change_pct)} in "
                    f"{'today' if o.market_open else 'its latest session'}.",
                    o.as_of,
                    "stock",
                )
            )
        if o.relative_volume is not None and o.relative_volume >= UNUSUAL_VOLUME:
            items.append(
                AttentionItem(
                    f"volume:{ticker}:{o.session_date}",
                    "unusual_volume",
                    2,
                    ticker,
                    f"Unusual volume in {ticker}",
                    f"{ticker} traded {o.relative_volume:.1f}x its 20-day average "
                    "volume, a sign of unusual interest.",
                    o.as_of,
                    "stock",
                )
            )
        for h in o.horizons:
            before = previous.get((ticker, h.key))
            if (
                before in ("bullish", "bearish")
                and h.direction
                in (
                    "bullish",
                    "bearish",
                )
                and before != h.direction
            ):
                items.append(
                    AttentionItem(
                        f"reversal:{ticker}:{h.key}:{o.session_date}",
                        "reversal",
                        3,
                        ticker,
                        f"{ticker} {h.label.lower()} flipped to {h.direction}",
                        f"The {HORIZON_DEFINITIONS[h.key].lower()} read changed "
                        f"from {before} to {h.direction} since the previous session.",
                        o.as_of,
                        "stock",
                    )
                )
        conflicts = [
            (h, w) for h in o.horizons for w in h.warnings if w.severity == "warning"
        ] + [(None, w) for w in o.warnings]
        if conflicts:
            h, w = conflicts[0]
            where = f" ({h.label.lower()})" if h else ""
            items.append(
                AttentionItem(
                    f"conflict:{ticker}:{o.session_date}",
                    "conflict",
                    2,
                    ticker,
                    f"Conflicting evidence for {ticker}{where}",
                    w.message,
                    o.as_of,
                    "stock",
                )
            )
        recent = [
            n
            for n in o.headlines
            if o.as_of is None or n.published_at >= o.as_of - timedelta(days=1)
        ]
        negative = [n for n in recent if n.tone == "negative"]
        positive = [n for n in recent if n.tone == "positive"]
        for tone, group in (("negative", negative), ("positive", positive)):
            if len(group) >= 2 or (tone == "negative" and group):
                items.append(
                    AttentionItem(
                        f"news:{ticker}:{tone}:{group[0].published_at.date()}",
                        "news",
                        2 if len(group) >= 2 else 1,
                        ticker,
                        f"{len(group)} {tone} headline(s) about {ticker}",
                        f'Latest: "{group[0].headline}"',
                        group[0].published_at,
                        "news",
                        group[0].url,
                    )
                )
        e = o.upcoming_earnings
        if e is not None and 0 <= (e.report_date - today).days <= EARNINGS_SOON_DAYS:
            days = (e.report_date - today).days
            when = (
                "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            )
            items.append(
                AttentionItem(
                    f"earnings:{ticker}:{e.report_date}",
                    "earnings",
                    2 if days <= 2 else 1,
                    ticker,
                    f"{ticker} reports earnings {when}",
                    f"Earnings are expected on {e.report_date.strftime('%a, %b %d')}. "
                    "Prices often move sharply around earnings.",
                    None,
                    "stock",
                )
            )
        if o.price is None or any(n.startswith("Could not load") for n in o.notes):
            missing = next((n for n in o.notes if n.startswith("Could not load")), "")
            items.append(
                AttentionItem(
                    f"data:{ticker}:{today}",
                    "missing_data",
                    2,
                    ticker,
                    f"Some data for {ticker} is missing",
                    missing or "No price data was available for this stock.",
                    None,
                    "stock",
                )
            )
    for ticker, events in filings.items():
        for f in events:
            base = f.form.split("/")[0]
            items.append(
                AttentionItem(
                    f"filing:{f.accession_no}",
                    "filing",
                    2 if base in ("8-K", "SC 13D", "S-1") else 1,
                    ticker,
                    f"{ticker} {_FILING_TITLES.get(base, f'filed a {f.form}')}",
                    f.summary,
                    f.filed_at,
                    "filing",
                    f.url,
                )
            )
    for ticker in failed:
        items.append(
            AttentionItem(
                f"data:{ticker}:{today}",
                "missing_data",
                2,
                ticker,
                f"Could not analyse {ticker}",
                "The analysis for this stock failed to load. Try refreshing.",
                None,
                "stock",
            )
        )
    epoch = datetime.min.replace(tzinfo=None)
    items.sort(
        key=lambda i: (
            -i.severity,
            -(i.at.replace(tzinfo=None) - epoch).total_seconds() if i.at else 0,
        )
    )
    # One item per id (the same filing can be listed under two forms).
    seen: set[str] = set()
    unique = []
    for item in items:
        if item.id not in seen:
            seen.add(item.id)
            unique.append(item)
    return unique


# Writes the "Your market briefing" sentences from fixed templates filled
# with real numbers. A sentence is skipped when its data is missing, so
# nothing is made up.
def briefing_sentences(
    outlooks: dict[str, TickerOutlook],
    overview: list[Indicator],
    attention: list[AttentionItem],
    *,
    market_open: bool,
) -> list[str]:
    sentences: list[str] = []
    when = "So far today" if market_open else "In the last session"

    moves = [
        f"the {i.name} {'rose' if i.change_pct > 0 else 'fell'} {_pct(i.change_pct)}"
        for i in overview
        if i.key != "volatility" and i.change_pct is not None
    ]
    if moves:
        sentences.append(f"{when}, {_list(moves)} (measured with ETFs).")

    movers = sorted(
        (o for o in outlooks.values() if o.change_pct is not None),
        key=lambda o: abs(o.change_pct),
        reverse=True,
    )
    if movers:
        top = movers[0]
        verb = "up" if top.change_pct > 0 else "down"
        ups = sum(1 for o in movers if o.change_pct > 0)
        downs = sum(1 for o in movers if o.change_pct < 0)
        sentences.append(
            f"Your biggest mover was {top.ticker}, {verb} {_pct(top.change_pct)}; "
            f"{ups} of your {len(movers)} stocks rose and {downs} fell."
        )

    by_industry: dict[str, list[TickerOutlook]] = defaultdict(list)
    for o in movers:
        if o.industry:
            by_industry[o.industry].append(o)
    for industry, group in sorted(by_industry.items()):
        if len(group) < 2:
            continue
        avg = sum(o.change_pct for o in group) / len(group)
        same_way = all((o.change_pct > 0) == (avg > 0) for o in group)
        if same_way and abs(avg) >= SECTOR_MOVE_PCT:
            sentences.append(
                f"Your stocks in the {industry} industry "
                f"({_list([o.ticker for o in group])}) "
                f"{'gained' if avg > 0 else 'came under selling pressure'}, "
                f"averaging {'+' if avg > 0 else '-'}{_pct(avg)}."
            )

    volume = [i for i in attention if i.kind == "unusual_volume"]
    if volume:
        sentences.append(
            f"{_list([i.ticker for i in volume])} traded on unusually high volume."
        )
    conflicts = [i for i in attention if i.kind == "conflict"]
    if conflicts:
        n = len(conflicts)
        sentences.append(
            f"{'One forecast contains' if n == 1 else f'{n} forecasts contain'} "
            f"conflicting evidence ({_list([i.ticker for i in conflicts])})."
        )
    reversals = [i for i in attention if i.kind == "reversal"]
    if reversals:
        sentences.append(
            f"Signal reversals since the previous session: "
            f"{_list([i.title for i in reversals])}."
        )
    earnings = [i for i in attention if i.kind == "earnings"]
    if earnings:
        sentences.append(f"Coming up: {_list([i.title for i in earnings])}.")
    urgent = [i for i in attention if i.severity >= 2]
    if urgent:
        n = len(urgent)
        sentences.append(
            f"{n} development{'s' if n != 1 else ''} "
            f"{'need' if n != 1 else 'needs'} your attention."
        )
    elif outlooks:
        sentences.append("Nothing in your watchlist needs urgent attention.")
    return sentences


# Builds the whole briefing: attention items first, then the sentences
# (which summarise some of those items).
def build_briefing(
    outlooks: dict[str, TickerOutlook],
    overview: list[Indicator],
    *,
    previous: dict[tuple[str, str], str],
    filings: dict[str, list[FilingEvent]],
    failed: list[str],
    market_open: bool,
    today: date,
) -> Briefing:
    attention = attention_items(
        outlooks, previous=previous, filings=filings, failed=failed, today=today
    )
    return Briefing(
        briefing_sentences(outlooks, overview, attention, market_open=market_open),
        attention,
    )
