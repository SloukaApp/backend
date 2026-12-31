from typing import Annotated

from fastapi import Depends

from src.core.dependencies import UoWDep
from src.modules.decks.service import DecksService


async def get_decks_service(uow: UoWDep) -> DecksService:
    return DecksService(uow)


DecksServiceDep = Annotated[DecksService, Depends(get_decks_service)]
