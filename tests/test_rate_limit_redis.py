import asyncio

import pytest
from redis.asyncio import BlockingConnectionPool, Redis

from src.core.config import RedisConfig
from src.core.errors import RateLimitExceededError
from src.core.rate_limit import Budget, RateLimiter
from src.core.redis import build_redis


async def test_redis_pool_wait_timeout_takes_precedence_over_dsn() -> None:
    config = RedisConfig.model_validate(
        {
            "dsn": "redis://localhost:6379/0?timeout=inf",
            "pool_wait_timeout": 0.1,
            "socket_timeout": 1.5,
        }
    )

    async with build_redis(config) as redis:
        pool = redis.connection_pool
        assert isinstance(pool, BlockingConnectionPool)
        assert pool.timeout == 0.1
        assert pool.connection_kwargs["socket_timeout"] == 1.5


async def test_last_allowed_request_and_recovery(
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    limiter = RateLimiter(redis, config.key_prefix)
    budgets = [Budget("search:ip", "search", 2, 2)]

    await limiter.check_many(budgets)
    await limiter.check_many(budgets)
    with pytest.raises(RateLimitExceededError) as denied:
        await limiter.check_many(budgets)

    retry_after = denied.value.retry_after_seconds
    assert 0 < retry_after <= 4
    await asyncio.sleep(retry_after)
    await limiter.check_many(budgets)


async def test_previous_window_still_counts_after_rollover(
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    limiter = RateLimiter(redis, config.key_prefix)
    window = 60
    seconds, micros = await redis.time()
    remaining = window - (seconds % window + micros / 1_000_000)
    if remaining < 1:
        await asyncio.sleep(remaining + 0.01)
        seconds, _ = await redis.time()
    interval = seconds // window

    # Seed a request accepted in the previous interval and one old enough to ignore.
    for subject, stored_interval in (("previous", interval - 1), ("older", interval - 2)):
        key = f"{config.key_prefix}:rate_limit:{{rate_limit}}:api:ip:{subject}"
        await redis.hset(key, mapping={"interval": stored_interval, "current": 1, "previous": 0})
        await redis.expire(key, 2 * window)

    with pytest.raises(RateLimitExceededError) as denied:
        await limiter.check_many([Budget("api:ip", "previous", window, 1)])
    assert 0 < denied.value.retry_after_seconds <= window
    await limiter.check_many([Budget("api:ip", "older", window, 1)])


@pytest.mark.parametrize("exhausted_first", [True, False])
async def test_denial_preserves_other_budget(
    redis_test_server: tuple[Redis, RedisConfig], exhausted_first: bool
) -> None:
    redis, config = redis_test_server
    limiter = RateLimiter(redis, config.key_prefix)
    exhausted = Budget("api:ip", "exhausted", 60, 1)
    available = Budget("search:ip", "available", 60, 2)
    await limiter.check_many([exhausted, available])

    budgets = [exhausted, available] if exhausted_first else [available, exhausted]
    with pytest.raises(RateLimitExceededError):
        await limiter.check_many(budgets)

    await limiter.check_many([available])
    with pytest.raises(RateLimitExceededError):
        await limiter.check_many([available])


async def test_retry_after_covers_longest_denied_budget(
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    limiter = RateLimiter(redis, config.key_prefix)
    budgets = [Budget("api:ip", "shared", 60, 1), Budget("search:ip", "specific", 300, 1)]
    await limiter.check_many(budgets)
    with pytest.raises(RateLimitExceededError) as denied:
        await limiter.check_many(budgets)
    assert 299 <= denied.value.retry_after_seconds <= 600
