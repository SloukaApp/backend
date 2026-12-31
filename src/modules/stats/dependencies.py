from typing import Annotated

from fastapi import Depends

from src.core.dependencies import UoWDep
from src.modules.stats.service import StatsService


async def get_stats_service(uow: UoWDep) -> StatsService:
    return StatsService(uow)


StatsServiceDep = Annotated[StatsService, Depends(get_stats_service)]
