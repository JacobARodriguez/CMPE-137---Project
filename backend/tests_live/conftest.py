"""Fixtures for the live smoke suite.

This directory is deliberately outside `testpaths = tests`, so a bare `pytest`
never collects it: these tests hit real provider APIs, consume free-tier quota,
and fail in an offline environment. Run them explicitly:

    python -m pytest tests_live -m live
"""

from __future__ import annotations

import pytest

from app.config import Settings


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings()


@pytest.fixture
def alpaca_credentials(settings: Settings) -> Settings:
    if not (settings.alpaca_api_key and settings.alpaca_api_secret):
        pytest.skip("ALPACA_API_KEY/ALPACA_API_SECRET not configured")
    return settings


@pytest.fixture
def finnhub_credentials(settings: Settings) -> Settings:
    if not settings.finnhub_api_key:
        pytest.skip("FINNHUB_API_KEY not configured")
    return settings


@pytest.fixture
def sec_identity(settings: Settings) -> Settings:
    # SEC needs no key, but it rejects requests without a contact address.
    if "example.com" in settings.sec_edgar_user_agent:
        pytest.skip("SEC_EDGAR_USER_AGENT still has the placeholder contact")
    return settings
