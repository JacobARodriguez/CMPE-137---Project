"""Ranking for ticker / company-name autocomplete.

Pure and provider-agnostic: the real (Alpaca asset list) and mock providers
both hand their symbol universe to `rank_symbols`, so suggestions behave the
same with or without keys.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.services.base import SymbolMatch

MAX_QUERY_LENGTH = 50
# Alpaca appends the share type to nearly every name; it is noise in a picker.
_NAME_SUFFIX = re.compile(r"\s+(Common Stock|Ordinary Shares|Common Shares)$", re.I)
# Major venues first; OTC listings rarely have the data the pipeline needs.
_OTC = "OTC"


# Company name without suffixes like "Inc." or "Corp.", for matching.
def clean_name(name: str) -> str:
    return _NAME_SUFFIX.sub("", " ".join(name.split()))


def rank_symbols(
    universe: Iterable[SymbolMatch], query: str, limit: int
) -> list[SymbolMatch]:
    """Best matches for `query`, which may be a ticker prefix or part of a name.

    Order: exact ticker (or a class share's base ticker, so "brk" ranks BRK.B
    above BRKC), ticker prefix, name prefix, a match starting at any word of the
    name, then name substring (3+ characters, so "a" does not match half the
    market).

    There is no popularity signal in the free asset list, so a generic phrase
    ("s&p 500") lists many funds with no guarantee the best known comes first.
    """
    text = " ".join((query or "").split())[:MAX_QUERY_LENGTH]
    if not text or limit <= 0:
        return []
    upper, lower = text.upper(), text.lower()
    at_word = re.compile(r"(?:^|[^a-z0-9])" + re.escape(lower))

    scored: list[tuple[tuple, SymbolMatch]] = []
    for match in universe:
        symbol = match.symbol.upper()
        name = match.name.lower()
        if symbol == upper or re.split(r"[.\-]", symbol)[0] == upper:
            rank = 0
        elif symbol.startswith(upper):
            rank = 1
        elif name.startswith(lower):
            rank = 2
        elif at_word.search(name):
            rank = 3
        elif len(lower) >= 3 and lower in name:
            rank = 4
        else:
            continue
        otc = match.exchange.upper() == _OTC
        scored.append(((rank, otc, len(symbol), symbol), match))

    scored.sort(key=lambda pair: pair[0])
    return [match for _, match in scored[:limit]]
