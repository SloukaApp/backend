from typing import Annotated

from fastapi import APIRouter, Query, status

from src.core.dependencies import UoWDep
from src.core.http_errors import error_responses
from src.modules.auth.dependencies import ConfirmedUserDep
from src.modules.stats.dependencies import StatsServiceDep
from src.modules.stats.schemas import (
    ActivityCalendarResponse,
    CurrentStreakResponse,
    StatsSummaryResponse,
)

router = APIRouter(
    prefix="/stats",
    tags=["stats"],
    responses=error_responses(status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN),
)


@router.get("/streak", response_model=CurrentStreakResponse)
async def get_current_streak(
    user: ConfirmedUserDep, service: StatsServiceDep, uow: UoWDep
) -> CurrentStreakResponse:
    """One accepted forward or reverse answer of any grade makes a local day active."""
    async with uow:
        result = await service.streak(user.id, user.timezone)
        return CurrentStreakResponse(**result.model_dump())


@router.get(
    "/calendar",
    response_model=ActivityCalendarResponse,
    responses=error_responses(status.HTTP_422_UNPROCESSABLE_CONTENT),
)
async def get_activity_calendar(
    year: Annotated[int, Query(ge=1, le=9999)],
    month: Annotated[int, Query(ge=1, le=12)],
    user: ConfirmedUserDep,
    service: StatsServiceDep,
    uow: UoWDep,
) -> ActivityCalendarResponse:
    """Return review days in the selected month using the current profile timezone."""
    async with uow:
        result = await service.calendar(user.id, user.timezone, year, month)
        return ActivityCalendarResponse(**result.model_dump())


@router.get("/summary", response_model=StatsSummaryResponse)
async def get_stats_summary(
    user: ConfirmedUserDep, service: StatsServiceDep, uow: UoWDep
) -> StatsSummaryResponse:
    """Count each accepted forward or reverse answer once, regardless of grade.

    Streaks count distinct local days in the current profile timezone.
    Empty histories have zero streaks and review counts.
    """
    async with uow:
        result = await service.summary(user.id, user.timezone)
        return StatsSummaryResponse(**result.model_dump())
