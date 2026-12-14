from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from src.core.dependencies import UoWDep
from src.core.http_errors import error_responses
from src.core.schemas import Page, PaginationParams
from src.core.telemetry import stage
from src.modules.auth.dependencies import ConfirmedUserDep
from src.modules.decks.dependencies import DecksServiceDep
from src.modules.decks.dto import CreateDeckInput, UpdateDeckInput
from src.modules.decks.schemas import (
    CreateDeckRequest,
    DeckListItemResponse,
    DeckPaginationParams,
    DeckResponse,
    SharedCardItemResponse,
    SharedCardResponse,
    SharedDeckResponse,
    UpdateDeckRequest,
)

router = APIRouter(
    prefix="/decks",
    tags=["decks"],
    responses=error_responses(
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_404_NOT_FOUND,
        status.HTTP_409_CONFLICT,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
    ),
)


@router.get("/", summary="List owned decks")
async def list_decks(
    pagination: Annotated[DeckPaginationParams, Query()],
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> Page[DeckListItemResponse]:
    async with uow:
        result = await service.list_decks(user.id, pagination.limit, pagination.offset)
        with stage("decks.response"):
            return Page[DeckListItemResponse].model_validate(result.model_dump())


@router.post("/", status_code=status.HTTP_201_CREATED, summary="Create a private deck")
async def create_deck(
    data: CreateDeckRequest, user: ConfirmedUserDep, service: DecksServiceDep, uow: UoWDep
) -> DeckResponse:
    async with uow:
        result = await service.create_deck(user.id, CreateDeckInput(name=data.name))
        with stage("decks.response"):
            return DeckResponse(**result.model_dump())


@router.patch("/{deck_id}", summary="Update an owned deck")
async def update_deck(
    deck_id: UUID,
    data: UpdateDeckRequest,
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> DeckResponse:
    async with uow:
        result = await service.update_deck(
            user.id, deck_id, UpdateDeckInput(**data.model_dump(exclude_unset=True))
        )
        with stage("decks.response"):
            return DeckResponse(**result.model_dump())


@router.delete(
    "/{deck_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an owned deck and its cards",
)
async def delete_deck(
    deck_id: UUID, user: ConfirmedUserDep, service: DecksServiceDep, uow: UoWDep
) -> None:
    async with uow:
        await service.delete_deck(user.id, deck_id)


@router.get("/{deck_id}/shared", summary="Open a deck shared by link")
async def get_shared_deck(
    deck_id: UUID, _user: ConfirmedUserDep, service: DecksServiceDep, uow: UoWDep
) -> SharedDeckResponse:
    async with uow:
        result = await service.get_shared_deck(deck_id)
        with stage("decks.response"):
            return SharedDeckResponse(**result.model_dump())


@router.get("/{deck_id}/shared/cards/", summary="List cards shared by link")
async def list_shared_cards(
    deck_id: UUID,
    pagination: Annotated[PaginationParams, Query()],
    _user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> Page[SharedCardItemResponse]:
    async with uow:
        result = await service.list_shared_cards(deck_id, pagination.limit, pagination.offset)
        with stage("decks.response"):
            return Page[SharedCardItemResponse].model_validate(result.model_dump())


@router.get("/{deck_id}/shared/cards/{card_id}", summary="Read shared card content")
async def get_shared_card(
    deck_id: UUID, card_id: UUID, _user: ConfirmedUserDep, service: DecksServiceDep, uow: UoWDep
) -> SharedCardResponse:
    async with uow:
        result = await service.get_shared_card(deck_id, card_id)
        with stage("decks.response"):
            return SharedCardResponse(**result.model_dump())


@router.post(
    "/{deck_id}/clone",
    status_code=status.HTTP_201_CREATED,
    summary="Clone a shared deck into a new private deck",
)
async def clone_shared_deck(
    deck_id: UUID,
    data: CreateDeckRequest,
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> DeckResponse:
    async with uow:
        result = await service.clone_shared_deck(user.id, deck_id, CreateDeckInput(name=data.name))
        with stage("decks.response"):
            return DeckResponse(**result.model_dump())
