from collections.abc import AsyncIterator
from datetime import UTC, datetime
from os import getenv
from secrets import token_urlsafe
from unittest.mock import AsyncMock
from uuid import UUID, uuid7

import httpx
import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete

from src import main
from src.core.config import RedisConfig, Settings, get_settings
from src.core.redis import build_redis
from src.core.uow import UnitOfWork
from src.modules.auth.domain import encode_access
from src.modules.decks.models import Deck
from src.modules.users.dto import CreateUserInput
from src.modules.users.models import User
from src.modules.users.service import UsersService
from tests.decks_support import AuthHeaders, DecksAPI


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
async def decks_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[DecksAPI]:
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
    app = main.create_app()
    app.dependency_overrides[get_settings] = lambda: settings

    def headers(user_id: UUID) -> AuthHeaders:
        token = encode_access(user_id, uuid7(), jwt_secret, datetime.now(UTC))
        return {"Authorization": f"Bearer {token}"}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver/api/v1/") as client,
    ):
        monkeypatch.setattr(app.state.redis, "eval", AsyncMock(return_value=0))
        sessions = app.state.session_factory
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
                client=client,
                owner=headers(owner_id),
                other=headers(other_id),
                unconfirmed=headers(unconfirmed_id),
                sessions=sessions,
            )
        finally:
            async with sessions.begin() as session:
                await session.execute(delete(Deck).where(Deck.user_id.in_(user_ids)))
                await session.execute(delete(User).where(User.id.in_(user_ids)))
