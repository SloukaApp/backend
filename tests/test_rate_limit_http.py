import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from src import main
from src.core.config import AppConfig, RateLimitConfig, RedisConfig, Settings, get_settings
from src.core.dependencies import get_uow
from src.core.redis import build_redis
from src.modules.auth.dependencies import get_auth_service
from src.modules.auth.errors import (
    InvalidAccessError,
    InvalidConfirmationError,
    InvalidPasswordResetError,
)

API = "/api/v1"
LOGIN = f"{API}/auth/login"
CONFIRM = f"{API}/auth/confirm-email"
RESET_CONFIRM = f"{API}/auth/password-reset/confirm"
ORIGIN = "http://localhost:8000"
IP = "192.0.2.10"
OTHER_IP = "192.0.2.20"


@pytest.fixture
async def api(
    monkeypatch: pytest.MonkeyPatch,
    redis_test_server: tuple[Redis, RedisConfig],
) -> AsyncIterator[httpx.AsyncClient]:
    redis, config = redis_test_server
    settings = Settings.model_construct(
        app=AppConfig(trusted_proxies=["127.0.0.1"]),
        redis=config,
        rate_limit=RateLimitConfig(
            api_ip_max_requests=6,
            login_ip_max_attempts=2,
            login_max_attempts=1,
            confirmation_email_max_attempts=1,
            confirmation_ip_max_attempts=1,
            password_reset_email_max_attempts=1,
            password_reset_ip_max_attempts=1,
        ),
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    app = main.create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_uow] = lambda: AsyncMock()
    auth = SimpleNamespace(
        login=AsyncMock(side_effect=InvalidAccessError),
        confirm_email=AsyncMock(side_effect=InvalidConfirmationError),
        confirm_password_reset=AsyncMock(side_effect=InvalidPasswordResetError),
    )
    app.dependency_overrides[get_auth_service] = lambda: auth
    app.state.redis = redis

    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"Origin": ORIGIN, "X-Request-ID": "rate-limit-test", "X-Forwarded-For": IP},
    ) as client:
        yield client


async def test_ip_budgets_are_checked_together_before_body_validation(
    api: httpx.AsyncClient,
) -> None:
    for _ in range(2):
        assert (await api.post(LOGIN, json={})).status_code == 422
    assert (await api.post(LOGIN, json={})).status_code == 429
    assert (await api.get(f"{API}/openapi.json")).status_code == 200
    assert (await api.get(f"{API}/docs")).status_code == 200
    assert (await api.get(f"{API}0/anything")).status_code == 404
    # The route rejection and exempt paths leave four shared requests.
    for _ in range(4):
        assert (await api.get(LOGIN)).status_code == 405
    assert (await api.get(LOGIN)).status_code == 429


async def test_auth_budgets_are_independent_of_ip_checks_and_each_other(
    api: httpx.AsyncClient,
) -> None:
    credentials = {"email": " Reader@Example.TEST ", "password": "dummy"}
    other_ip = {"X-Forwarded-For": OTHER_IP}
    assert (await api.post(LOGIN, json=credentials)).status_code == 401
    credentials["email"] = "reader@example.test"
    assert (await api.post(LOGIN, json=credentials)).status_code == 429
    assert (await api.post(LOGIN, json=credentials, headers=other_ip)).status_code == 401
    confirmation = {"email": credentials["email"], "token": "Abc123"}
    assert (await api.post(CONFIRM, json=confirmation)).status_code == 401
    other_email = {**confirmation, "email": "other@example.test"}
    ip_blocked = await api.post(CONFIRM, json=other_email)
    assert ip_blocked.status_code == 429
    assert int(ip_blocked.headers["Retry-After"]) > 0
    blocked = await api.post(CONFIRM, json=confirmation, headers=other_ip)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0


async def test_password_reset_uses_its_own_ip_and_account_limits(api: httpx.AsyncClient) -> None:
    reset = {"email": " Reader@Example.TEST ", "code": "Abc123", "new_password": "new-password"}
    assert (await api.post(RESET_CONFIRM, json=reset)).status_code == 401
    email_blocked = await api.post(RESET_CONFIRM, json=reset, headers={"X-Forwarded-For": OTHER_IP})
    assert email_blocked.status_code == 429
    assert int(email_blocked.headers["Retry-After"]) > 0
    ip_blocked = await api.post(RESET_CONFIRM, json={})
    assert ip_blocked.status_code == 429
    assert int(ip_blocked.headers["Retry-After"]) > 0
    assert (
        await api.post(CONFIRM, json={"email": reset["email"], "token": "Abc123"})
    ).status_code == 401


@pytest.mark.parametrize("redis_available", [True, False])
async def test_middleware_limit_errors_use_common_handlers(
    api: httpx.AsyncClient,
    redis_test_server: tuple[Redis, RedisConfig],
    monkeypatch: pytest.MonkeyPatch,
    redis_available: bool,
) -> None:
    with monkeypatch.context() as patch:
        if redis_available:
            for _ in range(2):
                assert (await api.post(LOGIN, json={})).status_code == 422
        else:
            patch.setattr(
                redis_test_server[0],
                "execute_command",
                AsyncMock(side_effect=RedisConnectionError("private diagnostic")),
            )
        response = await api.post(LOGIN, json={})
    assert len(response.headers["X-Request-ID"]) == 32
    assert response.headers["Access-Control-Allow-Origin"] == ORIGIN
    assert set(response.headers["Access-Control-Expose-Headers"].split(", ")) == {
        "Retry-After",
        "X-Request-ID",
    }
    if redis_available:
        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 0
        assert response.json() == {"detail": "Too many requests"}
    else:
        assert response.status_code == 503
        assert response.json() == {"detail": "Rate limit service unavailable"}


@pytest.mark.parametrize("release_before_timeout", [True, False])
async def test_rate_limit_waits_for_a_redis_connection(
    monkeypatch: pytest.MonkeyPatch,
    redis_test_server: tuple[Redis, RedisConfig],
    release_before_timeout: bool,
) -> None:
    _, server_config = redis_test_server
    config = server_config.model_copy(
        update={"max_connections": 1, "pool_wait_timeout": 2 if release_before_timeout else 0.05}
    )
    settings = Settings.model_construct(redis=config)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    app = main.create_app()

    @app.get(f"{API}/test-pool")
    async def check_pool() -> dict[str, bool]:
        return {"ok": True}

    transport = httpx.ASGITransport(app=app)
    async with (
        build_redis(config) as redis,
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        asyncio.timeout(5),
        asyncio.TaskGroup() as tasks,
    ):
        app.state.redis = redis
        async with redis.client():
            acquiring = asyncio.Event()
            acquire: Callable[[], Awaitable[object]] = redis.connection_pool.get_connection

            async def observe_acquisition() -> object:
                acquiring.set()
                return await acquire()

            monkeypatch.setattr(redis.connection_pool, "get_connection", observe_acquisition)
            request = tasks.create_task(
                client.get(f"{API}/test-pool", headers={"X-Request-ID": "pool-wait-test"})
            )
            # The sole connection is held, so the HTTP request must stay pending.
            _ = await acquiring.wait()
            assert not request.done()
            if not release_before_timeout:
                await request

    response = request.result()
    assert len(response.headers["X-Request-ID"]) == 32
    if release_before_timeout:
        assert response.status_code == 200
        assert response.json() == {"ok": True}
    else:
        assert response.status_code == 503
        assert response.json() == {"detail": "Rate limit service unavailable"}
