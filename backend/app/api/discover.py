"""Discover page: scanned results for a limited, stated universe of stocks."""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.api.market import _services
from app.config import Settings, get_settings
from app.pipeline.discover import DEFAULT_UNIVERSE, parse_universe, scan_state
from app.schemas import DiscoverResponse
from app.services.registry import ServiceBundle

discover_router = APIRouter(
    prefix="/discover", tags=["discover"], dependencies=[Depends(get_current_user)]
)


# GET /discover: the latest scan of the Discover universe. Starts a new
# scan in the background when the last one is older than the refresh time.
@discover_router.get("", response_model=DiscoverResponse)
async def discover(
    services: ServiceBundle = Depends(_services),
    settings: Settings = Depends(get_settings),
) -> DiscoverResponse:
    universe = parse_universe(settings.discover_universe)
    state = scan_state(
        services, universe, timedelta(minutes=max(settings.discover_refresh_minutes, 1))
    )
    label = (
        f"{len(universe)} large, actively traded US stocks"
        if universe == DEFAULT_UNIVERSE
        else f"{len(universe)} stocks configured for scanning"
    )
    return DiscoverResponse(
        universe_label=label,
        universe=list(universe),
        scanned_at=state.scanned_at,
        scanning=state.scanning,
        refresh_minutes=settings.discover_refresh_minutes,
        rows=[asdict(r) for r in state.rows],
        failed=state.failed,
        note=(
            f"Rankings cover only these {len(universe)} stocks, not the whole "
            "market. The quick scan uses price history and headlines; open a "
            "stock for the full analysis. For research, not recommendations."
        ),
    )
