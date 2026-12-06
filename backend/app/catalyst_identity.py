"""Bounded, deterministic event keys, independent of polling time."""

import hashlib
import json

from app.domain import Catalyst


# A stable ID for an event: a SHA-256 hash of where it came from and what
# it is. The same event fetched twice gets the same ID.
def event_key(source: str, ticker: str, kind: str, *identity) -> str:
    raw = json.dumps([source, ticker, kind, *identity], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


# A catalyst's ID (computing one if it has none yet).
def catalyst_key(catalyst: Catalyst) -> str:
    return catalyst.id or event_key(
        catalyst.source.value,
        catalyst.ticker,
        catalyst.type.value,
        catalyst.headline,
        catalyst.payload,
    )
