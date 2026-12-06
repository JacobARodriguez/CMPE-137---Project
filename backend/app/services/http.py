"""Shared HTTP plumbing for the real provider clients.

`real.py` requires that every outbound call carries an explicit timeout and that
no raw provider error escapes the services package. This module is where both
promises are kept, along with the three things a 60-second poll loop needs to
stay inside a free-tier quota: caching, rate limiting, and single-flight.

Why clients live here and not on the provider objects: `build_services()` runs
fresh on every backtest request, so a client created in a provider's `__init__`
would be rebuilt per request and never closed. Holding them in one registry also
means the rate limiter and cache are actually shared, which is the whole point
of having them.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from typing import Any, Callable

import httpx

from app.services.base import ProviderError, ProviderPremiumError

__all__ = [
    "ProviderError",
    "ProviderPremiumError",
    "ProviderHttp",
    "RateLimiter",
    "TtlCache",
    "aclose_all",
    "get_provider_http",
    "install_test_transport",
    "reset_http_clients",
]

logger = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
MAX_ATTEMPTS = 3
RETRY_BASE_SECONDS = 0.5  # tests set this to 0 so retry paths cost no wall time
RETRY_MAX_SECONDS = 4.0
MAX_RETRY_AFTER_SECONDS = 8.0
DEFAULT_CACHE_MAXSIZE = 512
MAX_RESPONSE_BYTES = 2_000_000


class RateLimiter:
    """Minimum-interval gate. Simpler than a token bucket and never bursts.

    Serialising a provider's requests is the point: SEC's fair-access ceiling is
    enforced per IP across every process we run, so bursting is what gets us
    throttled.
    """

    # `rate_per_sec` requests per second -> minimum gap between requests.
    def __init__(self, rate_per_sec: float) -> None:
        self._interval = 1.0 / rate_per_sec if rate_per_sec > 0 else 0.0
        self._next_allowed = 0.0
        self._lock = asyncio.Lock()

    # Waits until the next request is allowed, then reserves the following slot.
    async def acquire(self) -> None:
        if self._interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            wait = self._next_allowed - now
            if wait > 0:
                await asyncio.sleep(wait)
                now = time.monotonic()
            self._next_allowed = now + self._interval


class TtlCache:
    """Tiny monotonic-clock TTL cache over already-parsed payloads."""

    # An empty cache holding at most `maxsize` entries.
    def __init__(self, maxsize: int = DEFAULT_CACHE_MAXSIZE) -> None:
        self._entries: dict[str, tuple[float, Any]] = {}
        self._maxsize = maxsize

    # Returns (True, value) for a live entry, or (False, None) if missing or
    # expired.
    def get(self, key: str) -> tuple[bool, Any]:
        entry = self._entries.get(key)
        if entry is None:
            return False, None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            self._entries.pop(key, None)
            return False, None
        return True, value

    # Stores `value` for `ttl` seconds, evicting old entries when full.
    def set(self, key: str, value: Any, ttl: float) -> None:
        if ttl <= 0:
            return
        if len(self._entries) >= self._maxsize:
            self._evict()
        self._entries[key] = (time.monotonic() + ttl, value)

    # Drops expired entries, then the oldest ones if still over the limit.
    def _evict(self) -> None:
        now = time.monotonic()
        expired = [k for k, (exp, _) in self._entries.items() if exp <= now]
        for key in expired:
            self._entries.pop(key, None)
        if len(self._entries) >= self._maxsize and self._entries:
            oldest = min(self._entries, key=lambda k: self._entries[k][0])
            self._entries.pop(oldest, None)

    # Removes every entry.
    def clear(self) -> None:
        self._entries.clear()


class ProviderHttp:
    """One client, one rate limiter, and one cache for a single provider."""

    # One shared client per provider: base headers, rate limit and cache.
    def __init__(
        self,
        name: str,
        *,
        headers: dict[str, str] | None = None,
        rate_per_sec: float = 0.0,
        cache_maxsize: int = DEFAULT_CACHE_MAXSIZE,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.name = name
        self._client = httpx.AsyncClient(
            headers=headers or {}, timeout=TIMEOUT, transport=transport
        )
        self._limiter = RateLimiter(rate_per_sec)
        self._cache = TtlCache(cache_maxsize)
        self._inflight: dict[str, asyncio.Future] = {}

    # GET a JSON endpoint, served from cache when possible (`ttl` seconds).
    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        ttl: float = 0.0,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> Any:
        return await self._cached(
            url, params, ttl, lambda r: r.json(), headers=headers, max_bytes=max_bytes
        )

    # GET a text/XML document (used for SEC Form 4 XML), with caching.
    async def get_text(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        ttl: float = 0.0,
    ) -> str:
        return await self._cached(url, params, ttl, lambda r: r.text, headers=headers)

    def cache_negative(self, url: str, value: Any, ttl: float) -> None:
        """Remember a refusal so we stop re-probing a dead endpoint."""
        self._cache.set(self._key(url, None), value, ttl)

    # Whether a "not entitled" (premium-only) answer is cached for `url`, so we
    # stop asking for an endpoint the key cannot use.
    def cached_negative(self, url: str) -> tuple[bool, Any]:
        return self._cache.get(self._key(url, None))

    # Closes the underlying connection pool.
    async def aclose(self) -> None:
        await self._client.aclose()

    # -- internals -----------------------------------------------------------

    # Cache key: the URL plus its sorted query parameters.
    @staticmethod
    def _key(url: str, params: dict[str, Any] | None) -> str:
        if not params:
            return url
        rendered = "&".join(f"{k}={params[k]}" for k in sorted(params))
        return f"{url}?{rendered}"

    # Cache + single-flight: if the same request is already in progress, wait
    # for it instead of sending a duplicate.
    async def _cached(
        self,
        url: str,
        params: dict[str, Any] | None,
        ttl: float,
        extract: Callable[[httpx.Response], Any],
        *,
        headers: dict[str, str] | None = None,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> Any:
        key = self._key(url, params)
        hit, value = self._cache.get(key)
        if hit:
            return value

        # Single-flight. The runner gathers every watched ticker concurrently,
        # so without this one cache expiry becomes N simultaneous requests.
        existing = self._inflight.get(key)
        if existing is not None:
            return await asyncio.shield(existing)

        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._inflight[key] = future
        try:
            response = await self._request(url, params, headers, max_bytes)
            value = extract(response)
            self._cache.set(key, value, ttl)
            if not future.done():
                future.set_result(value)
            return value
        except BaseException as exc:
            if not future.done():
                future.set_exception(exc)
            raise
        finally:
            self._inflight.pop(key, None)
            # A future nobody awaited would log "exception was never retrieved".
            if future.done() and not future.cancelled() and future.exception():
                future.exception()

    # Sends the request with a timeout, retrying temporary failures (network
    # errors, 429 rate limits, 5xx) up to MAX_ATTEMPTS times. Errors are
    # converted into ProviderError so callers can fall back gracefully.
    async def _request(
        self,
        url: str,
        params: dict[str, Any] | None,
        headers: dict[str, str] | None,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            await self._limiter.acquire()
            try:
                response = await self._client.get(url, params=params, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = exc
                if attempt == MAX_ATTEMPTS:
                    raise ProviderError(self.name, f"transport failure: {exc}") from exc
                await self._sleep_before_retry(attempt, None)
                continue

            if response.status_code in (401, 403):
                raise ProviderPremiumError(
                    self.name,
                    f"not entitled ({response.status_code}): {_snippet(response)}",
                    response.status_code,
                )
            if response.status_code == 429 or response.status_code >= 500:
                last = ProviderError(
                    self.name,
                    f"HTTP {response.status_code}: {_snippet(response)}",
                    response.status_code,
                )
                if attempt == MAX_ATTEMPTS:
                    raise last
                await self._sleep_before_retry(attempt, response)
                continue
            if response.status_code >= 400:
                raise ProviderError(
                    self.name,
                    f"HTTP {response.status_code}: {_snippet(response)}",
                    response.status_code,
                )

            if len(response.content) > max_bytes:
                raise ProviderError(self.name, f"response exceeded {max_bytes} bytes")
            return response

        raise ProviderError(self.name, f"exhausted retries: {last}")

    # Exponential back-off (0.5 s, 1 s, 2 s ... max 4 s), or the server's
    # Retry-After header when it sends one.
    async def _sleep_before_retry(
        self, attempt: int, response: httpx.Response | None
    ) -> None:
        delay = min(RETRY_BASE_SECONDS * (2 ** (attempt - 1)), RETRY_MAX_SECONDS)
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    requested = float(retry_after)
                except ValueError:
                    requested = 0.0
                if 0 < requested <= MAX_RETRY_AFTER_SECONDS:
                    delay = max(delay, requested)
        if delay > 0:
            await asyncio.sleep(delay)


# First 200 characters of an error response, for log messages.
def _snippet(response: httpx.Response) -> str:
    try:
        return response.text[:200]
    except Exception:  # noqa: BLE001 - diagnostics must never mask the real error
        return "<unreadable body>"


# -- process-wide registry ---------------------------------------------------

_CLIENTS: dict[tuple[str, str, int], ProviderHttp] = {}
_TEST_TRANSPORTS: dict[str, httpx.AsyncBaseTransport] = {}


# Short hash of the auth headers, so clients with different keys are kept
# apart without storing the keys themselves in the registry key.
def _fingerprint(headers: dict[str, str] | None) -> str:
    if not headers:
        return "anon"
    raw = "|".join(f"{k}={headers[k]}" for k in sorted(headers))
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


# Forgets clients whose event loop has finished (e.g. between tests).
def _prune_dead_loops() -> None:
    for key in [k for k in _CLIENTS if k[2] not in _LIVE_LOOPS]:
        _CLIENTS.pop(key, None)


_LIVE_LOOPS: set[int] = set()


def get_provider_http(
    name: str,
    *,
    headers: dict[str, str] | None = None,
    rate_per_sec: float = 0.0,
    cache_maxsize: int = DEFAULT_CACHE_MAXSIZE,
) -> ProviderHttp:
    """Shared client for `name`, scoped to the credentials and the event loop.

    The loop is part of the key because `httpx.AsyncClient` binds its pool to
    the loop that created it, and `asyncio_mode = auto` gives every test its own
    loop. Reusing one across loops is an intermittent failure waiting to happen.
    """
    loop_id = id(asyncio.get_running_loop())
    _LIVE_LOOPS.add(loop_id)
    _prune_dead_loops()
    key = (name, _fingerprint(headers), loop_id)
    client = _CLIENTS.get(key)
    if client is None:
        client = ProviderHttp(
            name,
            headers=headers,
            rate_per_sec=rate_per_sec,
            cache_maxsize=cache_maxsize,
            transport=_TEST_TRANSPORTS.get(name),
        )
        _CLIENTS[key] = client
    return client


async def aclose_all() -> None:
    """Close every pooled client. Called from the app lifespan."""
    for client in list(_CLIENTS.values()):
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001 - shutdown must not raise
            logger.debug("Provider client close failed", exc_info=True)
    _CLIENTS.clear()
    _LIVE_LOOPS.clear()


def install_test_transport(
    name: str, handler: Callable[[httpx.Request], httpx.Response]
) -> None:
    """Route a provider's traffic through `httpx.MockTransport` (tests only).

    MockTransport opens no socket, so this stays compatible with the autouse
    fixture that blocks `socket.connect`.
    """
    _TEST_TRANSPORTS[name] = httpx.MockTransport(handler)
    for key in [k for k in _CLIENTS if k[0] == name]:
        _CLIENTS.pop(key, None)


def reset_http_clients() -> None:
    """Drop every pooled client, cache, and test transport (tests only)."""
    _CLIENTS.clear()
    _TEST_TRANSPORTS.clear()
    _LIVE_LOOPS.clear()
