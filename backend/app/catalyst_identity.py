"""Bounded, deterministic event keys, independent of polling time."""

import hashlib
import json

from app.domain import Catalyst


def event_key(source: str, ticker: str, kind: str, *identity) -> str:
    raw = json.dumps([source, ticker, kind, *identity], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def catalyst_key(catalyst: Catalyst) -> str:
    return catalyst.id or event_key(
        catalyst.source.value,
        catalyst.ticker,
        catalyst.type.value,
        catalyst.headline,
        catalyst.payload,
    )
