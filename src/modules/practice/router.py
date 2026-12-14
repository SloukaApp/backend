from uuid import UUID

from fastapi import APIRouter, Response, status

from src.core.dependencies import UoWDep
from src.core.http_errors import error_responses
from src.core.telemetry import stage
from src.modules.auth.dependencies import ConfirmedUserDep
from src.modules.practice.dependencies import PracticeServiceDep
from src.modules.practice.dto import AnswerInput
from src.modules.practice.schemas import (
    AnswerRequest,
    ReviewResponse,
    SessionResponse,
    StartSessionRequest,
)

router = APIRouter(
    prefix="/practice/sessions",
    tags=["practice"],
    responses=error_responses(
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
        status.HTTP_404_NOT_FOUND,
        status.HTTP_409_CONFLICT,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
    ),
)


@router.post(
    "/",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionResponse,
    responses={status.HTTP_204_NO_CONTENT: {"description": "No cards available"}},
)
async def start_session(
    data: StartSessionRequest, user: ConfirmedUserDep, service: PracticeServiceDep, uow: UoWDep
) -> SessionResponse | Response:
    async with uow:
        result = await service.start(user.id, data.deck_id, data.mode)
        if result is None:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        return SessionResponse(**result.model_dump())


@router.get("/{session_id}")
async def get_session(
    session_id: UUID, user: ConfirmedUserDep, service: PracticeServiceDep, uow: UoWDep
) -> SessionResponse:
    async with uow:
        result = await service.get(user.id, session_id)
        return SessionResponse(**result.model_dump())


@router.post("/{session_id}/finish")
async def finish_session(
    session_id: UUID, user: ConfirmedUserDep, service: PracticeServiceDep, uow: UoWDep
) -> SessionResponse:
    async with uow:
        result = await service.finish(user.id, session_id)
        return SessionResponse(**result.model_dump())


@router.post("/{session_id}/answers/")
async def accept_answer(
    session_id: UUID,
    data: AnswerRequest,
    user: ConfirmedUserDep,
    service: PracticeServiceDep,
    uow: UoWDep,
) -> ReviewResponse:
    with stage("practice.answer"):
        async with uow:
            result = await service.answer(user.id, session_id, AnswerInput(**data.model_dump()))
            return ReviewResponse(**result.model_dump())
