from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from src.core.dependencies import UoWDep
from src.core.http_errors import error_responses
from src.core.schemas import Page, PaginationParams
from src.core.telemetry import stage
from src.modules.auth.dependencies import ConfirmedUserDep
from src.modules.decks.dependencies import DecksServiceDep
from src.modules.decks.dto import (
    CreateCardInput,
    UpdateExampleInput,
    UpdateMeaningInput,
    UpdateNoteInput,
)
from src.modules.decks.schemas import (
    CardListItemResponse,
    CardNoteResponse,
    CardResponse,
    CreateCardRequest,
    ExampleResponse,
    MeaningResponse,
    UpdateExampleRequest,
    UpdateMeaningRequest,
    UpdateNoteRequest,
)

router = APIRouter(
    prefix="/decks/{deck_id}/cards",
    tags=["cards"],
    responses=error_responses(
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_404_NOT_FOUND,
        status.HTTP_409_CONFLICT,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
    ),
)


@router.post("/", status_code=status.HTTP_201_CREATED, summary="Create a card")
async def create_card(
    deck_id: UUID,
    data: CreateCardRequest,
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> CardResponse:
    async with uow:
        result = await service.create_card(
            user.id, deck_id, CreateCardInput.model_validate(data.model_dump())
        )
        with stage("decks.response"):
            return CardResponse.model_validate(result.model_dump())


@router.get("/", summary="List cards in an owned deck")
async def list_cards(
    deck_id: UUID,
    pagination: Annotated[PaginationParams, Query()],
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> Page[CardListItemResponse]:
    async with uow:
        result = await service.list_cards(user.id, deck_id, pagination.limit, pagination.offset)
        with stage("decks.response"):
            return Page[CardListItemResponse].model_validate(result.model_dump())


@router.get("/{card_id}", summary="Read a card")
async def get_card(
    deck_id: UUID, card_id: UUID, user: ConfirmedUserDep, service: DecksServiceDep, uow: UoWDep
) -> CardResponse:
    async with uow:
        result = await service.get_card(user.id, deck_id, card_id)
        with stage("decks.response"):
            return CardResponse.model_validate(result.model_dump())


@router.patch("/{card_id}/meanings/{meaning_id}", summary="Edit a card definition")
async def update_meaning(
    deck_id: UUID,
    card_id: UUID,
    meaning_id: UUID,
    data: UpdateMeaningRequest,
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> MeaningResponse:
    async with uow:
        result = await service.update_meaning(
            user.id, deck_id, card_id, meaning_id, UpdateMeaningInput(definition=data.definition)
        )
        with stage("decks.response"):
            return MeaningResponse.model_validate(result.model_dump())


@router.patch("/{card_id}/meanings/{meaning_id}/examples/{example_id}", summary="Edit an example")
async def update_example(
    deck_id: UUID,
    card_id: UUID,
    meaning_id: UUID,
    example_id: UUID,
    data: UpdateExampleRequest,
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> ExampleResponse:
    async with uow:
        result = await service.update_example(
            user.id, deck_id, card_id, meaning_id, example_id, UpdateExampleInput(text=data.text)
        )
        with stage("decks.response"):
            return ExampleResponse(id=result.id, text=result.text)


@router.delete(
    "/{card_id}/meanings/{meaning_id}/examples/{example_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an example",
)
async def delete_example(
    deck_id: UUID,
    card_id: UUID,
    meaning_id: UUID,
    example_id: UUID,
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> None:
    async with uow:
        await service.delete_example(user.id, deck_id, card_id, meaning_id, example_id)


@router.patch("/{card_id}/note", summary="Replace or clear a private card note")
async def update_note(
    deck_id: UUID,
    card_id: UUID,
    data: UpdateNoteRequest,
    user: ConfirmedUserDep,
    service: DecksServiceDep,
    uow: UoWDep,
) -> CardNoteResponse:
    async with uow:
        result = await service.update_note(
            user.id, deck_id, card_id, UpdateNoteInput(note=data.note)
        )
        with stage("decks.response"):
            return CardNoteResponse(note=result.note)


@router.delete("/{card_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a card")
async def delete_card(
    deck_id: UUID, card_id: UUID, user: ConfirmedUserDep, service: DecksServiceDep, uow: UoWDep
) -> None:
    async with uow:
        await service.delete_card(user.id, deck_id, card_id)
