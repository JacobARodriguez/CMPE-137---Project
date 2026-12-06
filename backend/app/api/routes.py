"""HTTP routes: auth, watchlist, rule sets, alerts, backtest."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.dashboard import dashboard_router
from app.api.discover import discover_router
from app.api.market import market_router
from app.api.news import news_router
from app.api.outlook import outlook_router
from app.config import Settings, get_settings
from app.db.models import (
    AlertRow,
    RuleRow,
    RuleSetRow,
    User,
    UserPreferencesRow,
    WatchlistItem,
)
from app.db.session import get_session
from app.domain import CatalystType, Direction, utcnow
from app.pipeline.backtest import run_backtest
from app.repository import rule_set_to_domain
from app.schemas import (
    AlertResponse,
    BacktestRequest,
    BacktestResponse,
    LoginRequest,
    PreferencesResponse,
    PreferencesUpdate,
    RegisterRequest,
    RuleSetCreate,
    RuleSetResponse,
    RuleSetUpdate,
    RuleSpecPayload,
    TokenResponse,
    UserResponse,
    WatchlistItemCreate,
    WatchlistItemResponse,
)
from app.security import create_access_token, hash_password, verify_password
from app.services.registry import build_services

router = APIRouter()

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ auth -----

auth_router = APIRouter(prefix="/auth", tags=["auth"])


# POST /auth/register: create an account (with a default rule set) and
# return a login token.
@auth_router.post("/register", response_model=TokenResponse, status_code=201)
async def register(
    body: RegisterRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    existing = await session.scalar(select(User).where(User.email == body.email))
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")

    user = User(email=body.email, hashed_password=hash_password(body.password))
    session.add(user)
    await session.flush()

    # Give every new account a sensible starting rule set so the dashboard is
    # not empty on first login.
    default_set = RuleSetRow(user_id=user.id, name="Default", combinator="or")
    default_set.rules = [
        RuleRow(type="orb", params={"minutes": 15, "threshold_pct": 0.1}),
        RuleRow(type="ema_cross", params={"fast": 9, "slow": 21}),
        RuleRow(type="volume_spike", params={"lookback": 20, "multiple": 2.0}),
        RuleRow(type="vwap_reclaim", params={"lookback": 30}),
    ]
    session.add(default_set)
    await session.commit()

    return TokenResponse(
        access_token=create_access_token(
            user.id, settings.secret_key, settings.access_token_ttl_minutes
        )
    )


# POST /auth/login: check the password and return a login token.
@auth_router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> TokenResponse:
    user = await session.scalar(select(User).where(User.email == body.email))
    if user is None or not verify_password(body.password, user.hashed_password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
    return TokenResponse(
        access_token=create_access_token(
            user.id, settings.secret_key, settings.access_token_ttl_minutes
        )
    )


# GET /auth/me: the signed-in user.
@auth_router.get("/me", response_model=UserResponse)
async def me(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse(id=user.id, email=user.email, created_at=user.created_at)


# GET /auth/me/preferences: per-user settings (onboarding status).
@auth_router.get("/me/preferences", response_model=PreferencesResponse)
async def get_preferences(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PreferencesResponse:
    row = await session.get(UserPreferencesRow, user.id)
    return PreferencesResponse(
        onboarding_completed=row is not None and row.onboarding_completed_at is not None
    )


# PUT /auth/me/preferences: save per-user settings.
@auth_router.put("/me/preferences", response_model=PreferencesResponse)
async def update_preferences(
    body: PreferencesUpdate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> PreferencesResponse:
    row = await session.get(UserPreferencesRow, user.id)
    if row is None:
        row = UserPreferencesRow(user_id=user.id)
        session.add(row)
    row.onboarding_completed_at = utcnow() if body.onboarding_completed else None
    await session.commit()
    return PreferencesResponse(onboarding_completed=body.onboarding_completed)


# ------------------------------------------------------------- watchlist -----

watchlist_router = APIRouter(prefix="/watchlist", tags=["watchlist"])


# GET /watchlist: the user's watched tickers.
@watchlist_router.get("", response_model=list[WatchlistItemResponse])
async def list_watchlist(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[WatchlistItemResponse]:
    rows = await session.scalars(
        select(WatchlistItem)
        .where(WatchlistItem.user_id == user.id)
        .order_by(WatchlistItem.ticker)
    )
    return [
        WatchlistItemResponse(
            id=r.id, ticker=r.ticker, sector=r.sector, created_at=r.created_at
        )
        for r in rows
    ]


# POST /watchlist: add a ticker (validated and normalised).
@watchlist_router.post("", response_model=WatchlistItemResponse, status_code=201)
async def add_to_watchlist(
    body: WatchlistItemCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> WatchlistItemResponse:
    ticker = body.ticker.strip().upper()
    existing = await session.scalar(
        select(WatchlistItem).where(
            WatchlistItem.user_id == user.id, WatchlistItem.ticker == ticker
        )
    )
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{ticker} already watched")

    item = WatchlistItem(user_id=user.id, ticker=ticker, sector=body.sector)
    session.add(item)
    await session.commit()
    await session.refresh(item)
    return WatchlistItemResponse(
        id=item.id, ticker=item.ticker, sector=item.sector, created_at=item.created_at
    )


# DELETE /watchlist/{ticker}: stop watching a ticker.
@watchlist_router.delete("/{ticker}", status_code=204)
async def remove_from_watchlist(
    ticker: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> None:
    result = await session.execute(
        delete(WatchlistItem).where(
            WatchlistItem.user_id == user.id,
            WatchlistItem.ticker == ticker.strip().upper(),
        )
    )
    if result.rowcount == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not on watchlist")
    await session.commit()


# ------------------------------------------------------------- rule sets -----

rules_router = APIRouter(prefix="/rule-sets", tags=["rule-sets"])


# Converts a database rule-set row into its API response shape.
def _rule_set_to_response(row: RuleSetRow) -> RuleSetResponse:
    return RuleSetResponse(
        id=row.id,
        name=row.name,
        combinator=row.combinator,
        is_active=row.is_active,
        created_at=row.created_at,
        rules=[
            RuleSpecPayload(type=r.type, params=r.params or {}, enabled=r.enabled)
            for r in row.rules
        ],
    )


# GET /rule-sets: the user's saved rule sets.
@rules_router.get("", response_model=list[RuleSetResponse])
async def list_rule_sets(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[RuleSetResponse]:
    rows = await session.scalars(
        select(RuleSetRow).where(RuleSetRow.user_id == user.id).order_by(RuleSetRow.id)
    )
    return [_rule_set_to_response(r) for r in rows]


# POST /rule-sets: save a new rule set (optionally making it active).
@rules_router.post("", response_model=RuleSetResponse, status_code=201)
async def create_rule_set(
    body: RuleSetCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RuleSetResponse:
    if body.is_active:
        # Exactly one active profile per user -- the pipeline reads that one.
        for other in await session.scalars(
            select(RuleSetRow).where(
                RuleSetRow.user_id == user.id, RuleSetRow.is_active.is_(True)
            )
        ):
            other.is_active = False

    row = RuleSetRow(
        user_id=user.id,
        name=body.name,
        combinator=body.combinator.value,
        is_active=body.is_active,
    )
    row.rules = [
        RuleRow(type=r.type.value, params=r.params, enabled=r.enabled)
        for r in body.rules
    ]
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _rule_set_to_response(row)


# PUT /rule-sets/{id}: replace a rule set's name, AND/OR and rules.
@rules_router.put("/{rule_set_id}", response_model=RuleSetResponse)
async def update_rule_set(
    rule_set_id: int,
    body: RuleSetUpdate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RuleSetResponse:
    target = await session.scalar(
        select(RuleSetRow).where(
            RuleSetRow.id == rule_set_id, RuleSetRow.user_id == user.id
        )
    )
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule set not found")

    target.name = body.name
    target.combinator = body.combinator.value
    # delete-orphan cascade removes the old rule rows on commit.
    target.rules = [
        RuleRow(type=r.type.value, params=r.params, enabled=r.enabled)
        for r in body.rules
    ]
    await session.commit()
    await session.refresh(target)
    return _rule_set_to_response(target)


# POST /rule-sets/{id}/activate: make this the active rule set (the
# others are deactivated, so exactly one is active).
@rules_router.post("/{rule_set_id}/activate", response_model=RuleSetResponse)
async def activate_rule_set(
    rule_set_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> RuleSetResponse:
    target = await session.scalar(
        select(RuleSetRow).where(
            RuleSetRow.id == rule_set_id, RuleSetRow.user_id == user.id
        )
    )
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule set not found")

    for other in await session.scalars(
        select(RuleSetRow).where(RuleSetRow.user_id == user.id)
    ):
        other.is_active = other.id == rule_set_id
    await session.commit()
    await session.refresh(target)
    return _rule_set_to_response(target)


# DELETE /rule-sets/{id}: delete an inactive rule set (409 if active).
@rules_router.delete("/{rule_set_id}", status_code=204)
async def delete_rule_set(
    rule_set_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> None:
    target = await session.scalar(
        select(RuleSetRow).where(
            RuleSetRow.id == rule_set_id, RuleSetRow.user_id == user.id
        )
    )
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule set not found")
    if target.is_active:
        raise HTTPException(
            409, "Activate another rule set before deleting this profile"
        )
    await session.delete(target)
    await session.commit()


# ---------------------------------------------------------------- alerts -----

alerts_router = APIRouter(prefix="/alerts", tags=["alerts"])


@alerts_router.get("", response_model=list[AlertResponse])
async def list_alerts(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    tickers: list[str] | None = Query(default=None),
    catalyst_types: list[CatalystType] | None = Query(default=None),
    direction: Direction | None = Query(default=None),
    min_confidence: float = Query(default=0.0, ge=0.0, le=1.0),
    confirmed_only: bool = Query(default=True),
    sort_by: str = Query(default="confidence", pattern="^(confidence|recency)$"),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AlertResponse]:
    """The dashboard's main query. Filters mirror the Flutter filter bar.

    Only tickers currently on the user's watchlist are returned: removing a
    ticker hides its alerts, and re-adding it brings them back.
    """
    stmt = select(AlertRow).where(
        AlertRow.user_id == user.id,
        AlertRow.ticker.in_(
            select(WatchlistItem.ticker).where(WatchlistItem.user_id == user.id)
        ),
    )

    if tickers:
        stmt = stmt.where(AlertRow.ticker.in_([t.strip().upper() for t in tickers]))
    if catalyst_types:
        stmt = stmt.where(AlertRow.catalyst_type.in_([c.value for c in catalyst_types]))
    if direction is not None:
        stmt = stmt.where(AlertRow.direction == direction.value)
    if min_confidence > 0:
        stmt = stmt.where(AlertRow.confidence >= min_confidence)
    if confirmed_only:
        stmt = stmt.where(AlertRow.status == "confirmed")

    order = AlertRow.confidence if sort_by == "confidence" else AlertRow.created_at
    stmt = stmt.order_by(order.desc()).limit(limit)

    rows = await session.scalars(stmt)
    return [
        AlertResponse(
            id=r.id,
            ticker=r.ticker,
            direction=r.direction,
            confidence=r.confidence,
            why=r.why,
            catalyst_type=r.catalyst_type,
            rule_tags=r.rule_tags or [],
            status=r.status,
            created_at=r.created_at,
        )
        for r in rows
    ]


# -------------------------------------------------------------- backtest -----

backtest_router = APIRouter(prefix="/backtest", tags=["backtest"])


@backtest_router.post("", response_model=BacktestResponse)
async def backtest(
    body: BacktestRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> BacktestResponse:
    """Replay a saved rule set over historical bars.

    Uses the same `evaluate_rule_set` the live engine uses, so results describe
    the rules the user is actually running.
    """
    row = await session.scalar(
        select(RuleSetRow).where(
            RuleSetRow.id == body.rule_set_id, RuleSetRow.user_id == user.id
        )
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Rule set not found")

    services = build_services(settings)
    try:
        bars = await services.market_data.get_bars(
            body.ticker.strip().upper(), body.bars
        )
    except Exception as exc:  # noqa: BLE001 - a dead provider is a 503, not a 500
        logger.warning("Backtest market data failed for %s: %s", body.ticker, exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Market data provider unavailable"
        ) from exc
    # `get_bars` returns a history floor, not an exact count, so the backtest
    # trims to exactly what the caller asked to replay.
    if body.bars > 0:
        bars = bars[-body.bars :]
    result = run_backtest(
        body.ticker.strip().upper(),
        bars,
        rule_set_to_domain(row),
        body.direction,
        horizon_bars=body.horizon_bars,
    )
    return BacktestResponse(**result.to_dict())


router.include_router(auth_router)
router.include_router(watchlist_router)
router.include_router(rules_router)
router.include_router(alerts_router)
router.include_router(backtest_router)
router.include_router(market_router)
router.include_router(outlook_router)
router.include_router(dashboard_router)
router.include_router(news_router)
router.include_router(discover_router)
