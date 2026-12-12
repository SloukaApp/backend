from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from src.core.uow import UnitOfWork
from src.modules.stats import repository
from src.modules.stats.domain import summarize
from src.modules.stats.dto import ActivityCalendar, CurrentStreak, StatsSummary


class StatsService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def streak(self, user_id: UUID, timezone: str | None) -> CurrentStreak:
        zone = timezone or "UTC"
        result = await repository.current_streak(
            self.uow.session, user_id, ZoneInfo(zone), datetime.now(UTC)
        )
        return CurrentStreak(
            current_streak=result.length,
            active_today=result.active_today,
            today=result.today,
            timezone=zone,
        )

    async def calendar(
        self, user_id: UUID, timezone: str | None, year: int, month: int
    ) -> ActivityCalendar:
        zone = timezone or "UTC"
        tz = ZoneInfo(zone)
        now = datetime.now(UTC)
        days = await repository.activity_dates(
            self.uow.session, user_id, tz, now, date(year, month, 1)
        )
        return ActivityCalendar(
            year=year,
            month=month,
            today=now.astimezone(tz).date(),
            timezone=zone,
            active_dates=days,
        )

    async def summary(self, user_id: UUID, timezone: str | None) -> StatsSummary:
        zone = ZoneInfo(timezone or "UTC")
        now = datetime.now(UTC)
        counts = await repository.daily_review_counts(self.uow.session, user_id, zone, now)
        return summarize(counts, now.astimezone(zone).date(), zone.key)
