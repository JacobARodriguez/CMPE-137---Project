"""Provider degradation notes, surfaced at /health.

`ServiceBundle.selection` answers "which implementation was chosen". It cannot
answer "that implementation is wired but refusing to serve us", which is exactly
what a premium-gated endpoint looks like. Without this, /health would report
`fundamentals: finnhub` while Finnhub quietly returned nothing.

`ServiceBundle` is frozen and `HealthResponse.services` is already
`dict[str, str]`, so a tiny process-wide note store is the smallest honest way
to carry that distinction.
"""

from __future__ import annotations

_NOTES: dict[str, str] = {}


def note(provider: str, text: str) -> None:
    """Record that `provider` is selected but degraded."""
    _NOTES[provider] = text


# Clears the note for a provider once it works again.
def clear(provider: str) -> None:
    _NOTES.pop(provider, None)


# All current provider notes (shown at /health).
def notes() -> dict[str, str]:
    return dict(_NOTES)


# Clears every note (used by tests).
def clear_all() -> None:
    _NOTES.clear()
