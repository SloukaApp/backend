from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from os import getenv
from secrets import token_urlsafe
from unittest.mock import AsyncMock
from uuid import UUID, uuid7

import httpx
import logfire
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete

from src import main
from src.core.config import LogfireConfig, RedisConfig, Settings, get_settings
from src.core.redis import build_redis
from src.core.uow import UnitOfWork
from src.modules.auth.domain import encode_access
from src.modules.decks.models import Deck
from src.modules.users.dto import CreateUserInput
from src.modules.users.models import User
from src.modules.users.service import UsersService
from tests.decks_support import AuthHeaders, DecksAPI
from tests.telemetry_support import local_export


@pytest.fixture
async def redis_test_server() -> AsyncIterator[tuple[Redis, RedisConfig]]:
    dsn = getenv("TEST_REDIS_DSN")
    if not dsn:
        message = "TEST_REDIS_DSN must point to a test Redis server"
        if getenv("CI", "").lower() == "true":
            pytest.fail(message)
        pytest.skip(message)

    config = RedisConfig.model_validate({"dsn": dsn, "key_prefix": f"slouka-test-{uuid7()}"})
    async with build_redis(config) as redis:
        try:
            await redis.ping()
        except RedisError:
            pytest.fail("Redis configured by TEST_REDIS_DSN is unavailable", pytrace=False)

        try:
            yield redis, config
        finally:
            keys = [key async for key in redis.scan_iter(match=f"{config.key_prefix}:*")]
            if keys:
                await redis.delete(*keys)


@pytest.fixture
def spans() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def reader() -> InMemoryMetricReader:
    return InMemoryMetricReader()


@pytest.fixture
def decks_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    dsn = getenv("TEST_DATABASE_DSN")
    if not dsn:
        pytest.skip("TEST_DATABASE_DSN must point to a migrated test PostgreSQL database")

    jwt_secret = token_urlsafe(48)
    settings = Settings.model_validate(
        {
            "db": {"dsn": dsn},
            "redis": {"dsn": "redis://localhost:6379"},
            "auth": {"jwt_secret": jwt_secret, "confirmation_secret": token_urlsafe(32)},
        }
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    return settings


@pytest.fixture
def trace_mode() -> str:
    return "sampled"


@pytest.fixture
def traced_settings(
    trace_mode: str,
    decks_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> Settings:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    for signal in ("TRACES", "METRICS", "LOGS"):
        monkeypatch.setenv(f"OTEL_{signal}_EXPORTER", "none")
    monkeypatch.setattr(logfire, "configure", local_export(logfire.configure, spans, reader))
    decks_settings.logfire = LogfireConfig(
        enabled=trace_mode != "disabled",
        sample_ratio=0 if trace_mode == "unsampled" else 1,
        token=SecretStr(token_urlsafe(32)),
    )
    return decks_settings


@asynccontextmanager
async def _app(
    decks_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[FastAPI]:
    app = main.create_app()
    app.dependency_overrides[get_settings] = lambda: decks_settings
    async with app.router.lifespan_context(app):
        monkeypatch.setattr(app.state.redis, "eval", AsyncMock(return_value=0))
        yield app


@pytest.fixture
async def telemetry_app(
    traced_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FastAPI]:
    async with _app(traced_settings, monkeypatch) as app:
        yield app


def _client(decks_app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=decks_app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver/api/v1/")


@pytest.fixture
async def telemetry_client(telemetry_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with _client(telemetry_app) as client:
        yield client


@pytest.fixture
async def traced_decks_api(
    telemetry_app: FastAPI, telemetry_client: httpx.AsyncClient, traced_settings: Settings
) -> AsyncIterator[DecksAPI]:
    async with _api(telemetry_app, telemetry_client, traced_settings) as api:
        yield api


@pytest.fixture
async def decks_api(
    decks_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[DecksAPI]:
    async with (
        _app(decks_settings, monkeypatch) as app,
        _client(app) as client,
        _api(app, client, decks_settings) as api,
    ):
        yield api


@asynccontextmanager
async def _api(
    decks_app: FastAPI, decks_client: httpx.AsyncClient, decks_settings: Settings
) -> AsyncGenerator[DecksAPI]:
    jwt_secret = decks_settings.auth.jwt_secret.get_secret_value()

    def headers(user_id: UUID) -> AuthHeaders:
        token = encode_access(user_id, uuid7(), jwt_secret, datetime.now(UTC))
        return {"Authorization": f"Bearer {token}"}

    sessions = decks_app.state.session_factory
    uow = UnitOfWork(sessions)
    users = UsersService(uow)
    user_ids: list[UUID] = []
    async with uow:
        for confirmed in (True, True, False):
            account = await users.create_user(
                CreateUserInput(
                    email=f"decks-{uuid7()}@example.test",
                    password="test-password",
                    consent=True,
                    consent_version="test",
                )
            )
            if confirmed:
                await users.confirm_email(account.id)
            user_ids.append(account.id)

    try:
        owner_id, other_id, unconfirmed_id = user_ids
        yield DecksAPI(
            client=decks_client,
            owner=headers(owner_id),
            other=headers(other_id),
            unconfirmed=headers(unconfirmed_id),
            sessions=sessions,
        )
    finally:
        async with sessions.begin() as session:
            await session.execute(delete(Deck).where(Deck.user_id.in_(user_ids)))
            await session.execute(delete(User).where(User.id.in_(user_ids)))
