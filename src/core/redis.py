import logging

from redis.asyncio import BlockingConnectionPool, Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError

from src.core.config import RedisConfig
from src.core.logging import LogEvent

logger = logging.getLogger(__name__)


def build_redis(config: RedisConfig) -> Redis:
    pool = BlockingConnectionPool.from_url(
        config.url,
        max_connections=config.max_connections,
        socket_timeout=config.socket_timeout,
        decode_responses=True,
    )
    # redis-py gives DSN query parameters precedence over from_url() kwargs.
    pool.timeout = config.pool_wait_timeout
    return Redis.from_pool(pool)


def log_redis_failure(operation: str, error: RedisError) -> None:
    # redis-py raises a generic connection error for a timed-out pool wait.
    if (
        isinstance(error, RedisConnectionError)
        and error.args == ("No connection available.",)
        and isinstance(error.__cause__, TimeoutError)
    ):
        event = LogEvent.REDIS_TIMEOUT
    else:
        event = LogEvent.REDIS_FAILURE
    logger.warning(event, extra={"operation": operation})
