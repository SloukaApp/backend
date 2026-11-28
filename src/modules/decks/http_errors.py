from fastapi import Request, status
from fastapi.responses import JSONResponse

from src.core.http_errors import ExceptionHandlers, error_response
from src.modules.decks.errors import (
    CardContentNotFoundError,
    CardWordConflictError,
    DeckNameConflictError,
    DeckNotFoundError,
    DeckOwnerNotFoundError,
    InvalidCardContentError,
    InvalidDeckNameError,
)


async def handle_deck_not_found(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_404_NOT_FOUND, "Deck not found")


async def handle_deck_owner_not_found(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_404_NOT_FOUND, "Deck owner not found")


async def handle_deck_name_conflict(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_409_CONFLICT, "A deck with this name already exists")


async def handle_invalid_deck_name(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid deck name")


async def handle_card_content_not_found(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_404_NOT_FOUND, "Card content not found")


async def handle_card_word_conflict(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_409_CONFLICT, "A card with this word already exists")


async def handle_invalid_card_content(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid card content")


EXCEPTION_HANDLERS: ExceptionHandlers = {
    CardContentNotFoundError: handle_card_content_not_found,
    CardWordConflictError: handle_card_word_conflict,
    InvalidCardContentError: handle_invalid_card_content,
    DeckNotFoundError: handle_deck_not_found,
    DeckOwnerNotFoundError: handle_deck_owner_not_found,
    DeckNameConflictError: handle_deck_name_conflict,
    InvalidDeckNameError: handle_invalid_deck_name,
}
