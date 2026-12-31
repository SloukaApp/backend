import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.core.redis import log_redis_failure, redis_call
from src.core.telemetry import stage
from src.core.telemetry.metrics import CacheOutcome, DictionaryOperation, record_cache
from src.modules.search.dto import SearchInput, WordQuery
from src.modules.search.errors import SearchCacheUnavailableError
from src.modules.search.parser import PARSER_VERSION

WORD_CACHE_VERSION = "2"


def _digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class CacheKey:
    operation: DictionaryOperation
    version: str
    digest: str

    @classmethod
    def words(cls, release_id: UUID, data: WordQuery) -> CacheKey:
        return cls(
            "words",
            WORD_CACHE_VERSION,
            _digest(str(release_id), data.query, data.limit, data.offset),
        )

    @classmethod
    def detail(cls, release_id: UUID, word_id: UUID) -> CacheKey:
        return cls("word_detail", WORD_CACHE_VERSION, _digest(str(release_id), str(word_id)))

    @classmethod
    def translation(cls, data: SearchInput, dictionaries: tuple[str, ...]) -> CacheKey:
        return cls("translate", PARSER_VERSION, _digest(data.query, dictionaries, data.page))


class RedisSearchCache:
    def __init__(self, redis: Redis, key_prefix: str, ttl_seconds: int) -> None:
        self.redis = redis
        self.key_prefix = key_prefix
        self.ttl_seconds = ttl_seconds

    def _key(self, key: CacheKey) -> str:
        return f"{self.key_prefix}:search:{key.version}:{key.operation}:{key.digest}"

    async def get[Result: BaseModel](
        self, key: CacheKey, result_type: type[Result]
    ) -> Result | None:
        with stage("search.cache.read") as span:
            outcome: CacheOutcome = "error"
            try:
                cache_key = self._key(key)
                with redis_call("GET"):
                    value = await self.redis.get(cache_key)
                outcome = "miss"
                if value is None:
                    return None
                result = result_type.model_validate_json(value, strict=True, extra="forbid")
                outcome = "hit"
                return result
            except ValidationError:
                return None
            except RedisError as exc:
                log_redis_failure("search cache read", exc)
                raise SearchCacheUnavailableError() from exc
            finally:
                record_cache(key.operation, outcome)
                if span is not None:
                    span.set_attribute("cache.outcome", outcome)

    async def put(self, key: CacheKey, result: BaseModel) -> None:
        with stage("search.cache.write"):
            try:
                cache_key = self._key(key)
                payload = result.model_dump_json()
                with redis_call("SET"):
                    await self.redis.set(cache_key, payload, ex=self.ttl_seconds)
            except RedisError as exc:
                log_redis_failure("search cache write", exc)
                raise SearchCacheUnavailableError() from exc
