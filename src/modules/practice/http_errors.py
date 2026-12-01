from fastapi import Request, status
from fastapi.responses import JSONResponse

from src.core.http_errors import ExceptionHandlers, error_response
from src.modules.practice.errors import PracticeNotFoundError, ReviewConflictError


async def handle_practice_not_found(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_404_NOT_FOUND, "Session or card not found")


async def handle_review_conflict(_request: Request, _exc: Exception) -> JSONResponse:
    return error_response(status.HTTP_409_CONFLICT, "Conflicting review")


EXCEPTION_HANDLERS: ExceptionHandlers = {
    PracticeNotFoundError: handle_practice_not_found,
    ReviewConflictError: handle_review_conflict,
}
