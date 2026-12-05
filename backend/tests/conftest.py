"""Hermetic settings and per-test databases; never start the polling lifespan."""

import socket

import httpx
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings, get_settings
from app.db.models import Base
from app.db.session import get_session
from app.main import app
from app.pipeline.discover import clear_scans
from app.pipeline.outlook import clear_outlook_cache


@pytest_asyncio.fixture(autouse=True)
async def offline_environment(monkeypatch):
    # Cached outlooks are keyed by event loop id, which tests can reuse.
    clear_outlook_cache()
    clear_scans()
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
        monkeypatch.delenv(name.lower(), raising=False)

    def no_network(*args, **kwargs):
        raise AssertionError("Tests must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)


@pytest_asyncio.fixture
async def api(tmp_path):
    settings = Settings(
        _env_file=None,
        service_mode="mock",
        materiality_backend="mock",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'api.sqlite').as_posix()}",
        redis_url=None,
    )
    engine = create_async_engine(settings.database_url)

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async def session_override():
        async with factory() as session:
            yield session

    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        # ASGITransport runs actual routes/auth/serialization in-process and
        # deliberately does not run lifespan (no global DB or polling worker).
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client, factory, settings
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
        await engine.dispose()
