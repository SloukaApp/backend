from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from src.core.dependencies import UoWDep
from src.core.http_errors import error_responses
from src.modules.auth.dependencies import get_confirmed_user
from src.modules.search.dependencies import (
    SearchServiceDep,
    TranslationServiceDep,
    check_word_account_limit,
    map_word_database_errors,
)
from src.modules.search.dto import SearchInput, WordQuery
from src.modules.search.schemas import (
    SearchRequest,
    TranslateResponse,
    WordDetailResponse,
    WordPageResponse,
    WordRequest,
)

router = APIRouter(
    tags=["search"],
    responses=error_responses(
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        status.HTTP_503_SERVICE_UNAVAILABLE,
    ),
)
_word_dependencies = [
    Depends(map_word_database_errors, scope="function"),
    Depends(check_word_account_limit),
]


@router.get("/words", summary="Look up Belarusian words", dependencies=_word_dependencies)
async def words(
    data: Annotated[WordRequest, Query()],
    uow: UoWDep,
    service: SearchServiceDep,
) -> WordPageResponse:
    async with uow:
        result = await service.lookup(WordQuery(**data.model_dump()))
        return WordPageResponse(**result.model_dump())


@router.get(
    "/words/{word_id}",
    summary="Get a Belarusian word and its dictionary entries",
    dependencies=_word_dependencies,
    responses=error_responses(status.HTTP_404_NOT_FOUND),
)
async def word_detail(word_id: UUID, uow: UoWDep, service: SearchServiceDep) -> WordDetailResponse:
    async with uow:
        result = await service.detail(word_id)
        return WordDetailResponse(**result.model_dump())


@router.get(
    "/translate",
    summary="Translate Russian into Belarusian",
    dependencies=[Depends(get_confirmed_user)],
    responses=error_responses(status.HTTP_502_BAD_GATEWAY),
)
async def translate(
    data: Annotated[SearchRequest, Query()],
    service: TranslationServiceDep,
) -> TranslateResponse:
    result = await service.translate(SearchInput(**data.model_dump()))
    return TranslateResponse(**result.model_dump())
