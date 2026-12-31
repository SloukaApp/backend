import logging
from asyncio import CancelledError
from collections.abc import Generator
from contextlib import contextmanager
from time import perf_counter
from typing import Literal, cast, override

from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.connection import AbstractConnection
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

from src.core.config import RedisConfig
from src.core.logging import LogEvent
from src.core.telemetry.metrics import current_request
from src.core.telemetry.tracing import stage

logger = logging.getLogger(__name__)


def _pool_timeout(error: RedisError) -> bool:
    # redis-py raises a generic connection error for a timed-out pool wait.
    return (
        isinstance(error, RedisConnectionError)
        and error.args == ("No connection available.",)
        and isinstance(error.__cause__, TimeoutError)
    )


@contextmanager
def redis_call(operation: Literal["EVAL", "GET", "SET", "pool.acquire"]) -> Generator[None]:
    """Measure the client call, including its nested pool checkout, without keys or arguments."""
    request = current_request()
    if request is None:
        yield
        return
    with stage(f"redis.{operation}") as span:
        outcome = "error"
        started = perf_counter()
        try:
            yield
            outcome = "ok"
        except CancelledError:
            outcome = "cancelled"
            raise
        except RedisError as exc:
            if _pool_timeout(exc) or isinstance(exc, RedisTimeoutError):
                outcome = "timeout"
            raise
        finally:
            request.metrics.redis_client.record(
                perf_counter() - started, {"operation": operation, "outcome": outcome}
            )
            if span is not None:
                span.set_attribute("redis.outcome", outcome)


class _RedisPool(BlockingConnectionPool):
    @override
    async def get_connection(self, *args: object, **kwargs: object) -> AbstractConnection:
        with redis_call("pool.acquire"):
            # redis-py leaves the blocking override untyped.
            connection = await super().get_connection(*args, **kwargs)  # type: ignore[no-untyped-call]
            return cast(AbstractConnection, connection)


def build_redis(config: RedisConfig) -> Redis:
    pool = _RedisPool.from_url(
        config.url,
        max_connections=config.max_connections,
        socket_timeout=config.socket_timeout,
        decode_responses=True,
    )
    # redis-py gives DSN query parameters precedence over from_url() kwargs.
    pool.timeout = config.pool_wait_timeout
    return Redis.from_pool(pool)


def log_redis_failure(operation: str, error: RedisError) -> None:
    event = LogEvent.REDIS_TIMEOUT if _pool_timeout(error) else LogEvent.REDIS_FAILURE
    logger.warning(event, extra={"operation": operation})
