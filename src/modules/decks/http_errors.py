from fastapi import Request, status
from fastapi.responses import JSONResponse

from src.core.http_errors import ExceptionHandlers, error_response
from src.modules.decks.errors import (
    DeckNameConflictError,
    DeckNotFoundError,
    DeckOwnerNotFoundError,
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


EXCEPTION_HANDLERS: ExceptionHandlers = {
    DeckNotFoundError: handle_deck_not_found,
    DeckOwnerNotFoundError: handle_deck_owner_not_found,
    DeckNameConflictError: handle_deck_name_conflict,
    InvalidDeckNameError: handle_invalid_deck_name,
}
