from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.core.config import Settings
from src.core.errors import RateLimitUnavailableError
from src.core.uow import UnitOfWork


async def get_uow(request: Request) -> UnitOfWork:
    session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    return UnitOfWork(session_factory)


def get_redis(request: Request) -> Redis:
    redis: Redis = request.app.state.redis
    return redis


def get_client_ip(request: Request) -> str:
    if request.client is None:
        raise RateLimitUnavailableError()
    return request.client.host


async def provide_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def provide_redis(request: Request) -> Redis:
    return get_redis(request)


async def provide_client_ip(request: Request) -> str:
    return get_client_ip(request)


UoWDep = Annotated[UnitOfWork, Depends(get_uow)]
SettingsDep = Annotated[Settings, Depends(provide_settings)]
RedisDep = Annotated[Redis, Depends(provide_redis)]
ClientIPDep = Annotated[str, Depends(provide_client_ip)]
