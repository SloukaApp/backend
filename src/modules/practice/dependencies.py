from typing import Annotated

from fastapi import Depends

from src.core.dependencies import UoWDep
from src.modules.decks.dependencies import DecksServiceDep
from src.modules.practice.service import PracticeService


async def get_practice_service(uow: UoWDep, decks: DecksServiceDep) -> PracticeService:
    return PracticeService(uow, decks)


PracticeServiceDep = Annotated[PracticeService, Depends(get_practice_service)]
