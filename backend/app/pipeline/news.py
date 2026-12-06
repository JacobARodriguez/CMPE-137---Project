"""News for the News & Filings page: tone, relevance, de-duplication and
grouping of articles about the same event.

Builds on the outlook's keyword tone reading and company matching rather than
adding a second sentiment system. Tone describes the wording, not market
impact: "positive" means the headline uses positive cue words, nothing more.
Summaries are the provider's own text, truncated; nothing is generated, and
nothing is inferred from a headline alone.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.pipeline.outlook import _NEGATIVE_RE, _POSITIVE_RE, _mentions_company
from app.services.base import NewsItem

SUMMARY_LIMIT = 280
# Articles this similar (shared significant words), published within this
# window, are treated as coverage of one event.
SIMILARITY = 0.5
GROUP_WINDOW = timedelta(hours=36)

_STOPWORDS = frozenset(
    "the a an and or of to in on for with at by from as is are was were be "
    "its it this that after over amid into says said will could may new than "
    "stock stocks shares share why what how here".split()
)


# One article for the News page after duplicates are merged.
@dataclass(frozen=True, slots=True)
class Article:
    id: str
    headline: str
    tickers: tuple[str, ...]
    company: str
    published_at: datetime
    source: str  # original publisher
    provider: str  # which data provider delivered it
    sentiment: str  # "positive" | "negative" | "neutral" | "uncertain"
    relevance: str  # "high" | "medium" | "low" | "market"
    summary: str
    url: str | None
    similar_count: int = 0
    similar_sources: tuple[str, ...] = ()


def sentiment(headline: str) -> str:
    """Wording-based tone. Mixed cue words are "uncertain", never forced."""
    lowered = headline.lower()
    pos = len(_POSITIVE_RE.findall(lowered))
    neg = len(_NEGATIVE_RE.findall(lowered))
    if pos and neg:
        return "uncertain"
    if pos:
        return "positive"
    if neg:
        return "negative"
    return "neutral"


# "high" if the headline names the company, "medium" if only the body
# does, otherwise "market" news.
def relevance(item: NewsItem, ticker: str, company: str) -> str:
    if _mentions_company(item.headline, ticker, company):
        return "high"
    if item.body and _mentions_company(item.body[:600], ticker, company):
        return "medium"
    return "low"


# Lower-cases and collapses whitespace, for exact-duplicate checks.
def _norm(text: str) -> str:
    return " ".join(text.lower().split())


# Meaningful words of a headline (4+ letters, common words removed).
def _tokens(text: str) -> set[str]:
    return {
        w
        for w in re.findall(r"[a-z0-9]+", text.lower())
        if len(w) >= 4 and w not in _STOPWORDS
    }


# Two headlines are near-duplicates when they share enough words
# (Jaccard similarity >= SIMILARITY).
def _similar(a: set[str], b: set[str]) -> bool:
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= SIMILARITY


def build_articles(
    rows: list[tuple[NewsItem, str, str, str]],
    *,
    include_low: bool = False,
) -> list[Article]:
    """rows: (item, provider, ticker, company). Newest first.

    Exact duplicates (same URL or headline) are merged, keeping every ticker
    they mention. Near-duplicates about the same event are grouped under the
    newest article, so ten rewrites of one story read as one development.
    """
    merged: dict[str, dict] = {}
    order: list[str] = []
    for item, provider, ticker, company in sorted(
        rows, key=lambda r: r[0].published_at, reverse=True
    ):
        level = relevance(item, ticker, company) if ticker else "market"
        if level == "low" and not include_low:
            continue
        key = item.url or _norm(item.headline)
        dup = merged.get(key) or next(
            (m for m in merged.values() if m["norm"] == _norm(item.headline)), None
        )
        if dup is not None:
            if ticker and ticker not in dup["tickers"]:
                dup["tickers"].append(ticker)
            continue
        merged[key] = {
            "item": item,
            "provider": provider,
            "tickers": [ticker] if ticker else [],
            "company": company,
            "relevance": level,
            "norm": _norm(item.headline),
            "tokens": _tokens(item.headline),
        }
        order.append(key)

    groups: list[dict] = []
    for key in order:
        m = merged[key]
        home = next(
            (
                g
                for g in groups
                if g["item"].published_at - m["item"].published_at <= GROUP_WINDOW
                and _similar(g["tokens"], m["tokens"])
            ),
            None,
        )
        if home is None:
            m["similar"] = []
            groups.append(m)
        else:
            home["similar"].append(m)
            for t in m["tickers"]:
                if t not in home["tickers"]:
                    home["tickers"].append(t)

    articles: list[Article] = []
    for g in groups:
        item: NewsItem = g["item"]
        summary = " ".join(item.body.split())
        if len(summary) > SUMMARY_LIMIT:
            summary = summary[: SUMMARY_LIMIT - 3].rsplit(" ", 1)[0] + "..."
        articles.append(
            Article(
                id="news:" + hashlib.sha1(g["norm"].encode()).hexdigest()[:16],
                headline=item.headline,
                tickers=tuple(g["tickers"]),
                company=g["company"],
                published_at=item.published_at,
                source=item.source or g["provider"],
                provider=g["provider"],
                sentiment=sentiment(item.headline),
                relevance=g["relevance"],
                summary=summary,
                url=item.url,
                similar_count=len(g["similar"]),
                similar_sources=tuple(
                    dict.fromkeys(
                        s["item"].source or s["provider"] for s in g["similar"]
                    )
                ),
            )
        )
    return articles
