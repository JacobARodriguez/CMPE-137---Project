"""Application configuration.

Every external dependency is optional. With no environment configured at all the
app boots on SQLite, an in-memory catalyst-window store, and mock data services,
which is what the offline test suite and `python -m app.demo` exercise.
"""

from __future__ import annotations

from enum import Enum
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class ServiceMode(str, Enum):
    """How to choose between real and mock provider implementations."""

    AUTO = "auto"  # real when that provider's key is set, mock otherwise
    MOCK = "mock"  # always mock, even if keys are present


# Which engine rates how important a news item or filing is.
class MaterialityBackend(str, Enum):
    MOCK = "mock"
    CLAUDE = "claude"
    FINBERT = "finbert"


# All settings, read from environment variables or backend/.env (names
# are case-insensitive, e.g. ALPACA_API_KEY -> alpaca_api_key). Every
# field has a default, so the app runs with no .env at all.
class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Core
    confluence_env: str = "dev"
    # >=32 bytes so HS256 does not warn. Overridden via SECRET_KEY in any
    # real deployment -- see `warn_if_insecure`.
    secret_key: str = "dev-only-insecure-key-not-for-production-use"
    access_token_ttl_minutes: int = 60 * 12
    database_url: str = "sqlite+aiosqlite:///./confluence.db"
    redis_url: str | None = None

    # Pipeline
    poll_interval_seconds: int = 60
    bar_lookback: int = 200

    # Provider selection
    service_mode: ServiceMode = ServiceMode.AUTO

    # Provider credentials
    alpaca_api_key: str | None = None
    alpaca_api_secret: str | None = None
    unusual_whales_api_key: str | None = None
    finnhub_api_key: str | None = None
    sec_edgar_user_agent: str = "Confluence/0.1 (contact@example.com)"
    # SEC EDGAR needs no API key, so there is no credential for SERVICE_MODE=auto
    # to key off. Opt in explicitly once the real client is implemented.
    enable_real_filings: bool = False

    # Provider tuning. Caching is what keeps a 60-second poll loop inside the
    # free-tier quotas; see docs/ARCHITECTURE.md for the arithmetic.
    alpaca_feed: str = "iex"
    # Feed for /market/{ticker}/snapshot. Free plans may use "iex" (real-time,
    # one venue) or "delayed_sip" (all venues, 15 minutes late).
    alpaca_snapshot_feed: str = "iex"
    # Trading API host, used for the tradable-asset list behind ticker search.
    # Paper by default; paper keys also work for market data.
    alpaca_trading_url: str = "https://paper-api.alpaca.markets"
    alpaca_data_delay_minutes: int = 16
    market_data_cache_seconds: float = 55.0
    submissions_cache_seconds: float = 900.0
    earnings_cache_seconds: float = 1800.0

    # Discover page: the stocks scanned (comma-separated; empty = the built-in
    # list of 45 large, liquid US stocks) and how often the scan may rerun.
    discover_universe: str = ""
    discover_refresh_minutes: int = 30

    # Materiality scoring
    materiality_backend: MaterialityBackend = MaterialityBackend.MOCK
    anthropic_api_key: str | None = None

    # Use simulated prices unless BOTH Alpaca key and secret are set (or
    # SERVICE_MODE=mock forces mocks).
    @property
    def use_mock_market_data(self) -> bool:
        return self.service_mode is ServiceMode.MOCK or not (
            self.alpaca_api_key and self.alpaca_api_secret
        )

    # Use simulated options flow unless an Unusual Whales key is set.
    @property
    def use_mock_options_flow(self) -> bool:
        return self.service_mode is ServiceMode.MOCK or not self.unusual_whales_api_key

    # Use simulated fundamentals unless a Finnhub key is set.
    @property
    def use_mock_fundamentals(self) -> bool:
        return self.service_mode is ServiceMode.MOCK or not self.finnhub_api_key

    # Use simulated filings unless ENABLE_REAL_FILINGS=true (SEC needs no key).
    @property
    def use_mock_filings(self) -> bool:
        return self.service_mode is ServiceMode.MOCK or not self.enable_real_filings


DEV_SECRET_KEY = "dev-only-insecure-key-not-for-production-use"


def warn_if_insecure(settings: Settings) -> list[str]:
    """Configuration problems that matter outside local development."""
    problems: list[str] = []
    if settings.confluence_env != "dev" and settings.secret_key == DEV_SECRET_KEY:
        problems.append("SECRET_KEY is still the development default")
    if settings.confluence_env != "dev" and settings.database_url.startswith("sqlite"):
        problems.append("DATABASE_URL is SQLite; use PostgreSQL outside dev")
    return problems


# The settings, loaded once and cached for the life of the process.
@lru_cache
def get_settings() -> Settings:
    return Settings()
