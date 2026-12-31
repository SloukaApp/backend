from collections.abc import AsyncIterator
from typing import Annotated, cast

from asyncpg.exceptions import PostgresError  # type: ignore[import-untyped]
from fastapi import Depends, Request
from sqlalchemy.exc import SQLAlchemyError

from src.core.dependencies import RedisDep, SettingsDep, UoWDep
from src.core.rate_limit import Budget, RateLimiter
from src.modules.auth.dependencies import ConfirmedUserDep
from src.modules.search.cache import RedisSearchCache
from src.modules.search.errors import SearchUnavailableError
from src.modules.search.service import SearchService, TranslationService
from src.modules.search.verbum import VerbumClient


async def check_word_account_limit(
    account: ConfirmedUserDep, redis: RedisDep, settings: SettingsDep
) -> None:
    limits = settings.rate_limit
    budget = Budget(
        name="search:account",
        subject=str(account.id),
        window=limits.search_account_window_seconds,
        maximum=limits.search_account_max_requests,
    )
    await RateLimiter(redis, settings.redis.key_prefix).check_many([budget])


async def map_word_database_errors() -> AsyncIterator[None]:
    """Cover connection failures during authentication, dictionary reads and UoW exit."""
    try:
        yield
    except (SQLAlchemyError, PostgresError, OSError) as exc:
        raise SearchUnavailableError() from exc


async def get_search_cache(redis: RedisDep, settings: SettingsDep) -> RedisSearchCache:
    return RedisSearchCache(
        redis, key_prefix=settings.redis.key_prefix, ttl_seconds=settings.cache.ttl_days * 86400
    )


SearchCacheDep = Annotated[RedisSearchCache, Depends(get_search_cache)]


async def get_search_service(uow: UoWDep, cache: SearchCacheDep) -> AsyncIterator[SearchService]:
    service = SearchService(uow, cache)
    yield service
    # The router has committed its read scope, but a cache outage can still return a 503.
    await service.cache_result()


async def get_translation_service(
    request: Request, cache: SearchCacheDep, settings: SettingsDep
) -> TranslationService:
    return TranslationService(
        client=cast(VerbumClient, request.app.state.verbum_client),
        cache=cache,
        dictionaries=settings.verbum.dictionary_ids,
    )


SearchServiceDep = Annotated[SearchService, Depends(get_search_service, scope="function")]
TranslationServiceDep = Annotated[TranslationService, Depends(get_translation_service)]
