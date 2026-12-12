from calendar import monthrange
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.practice.models import PracticeSession, Review, SessionCard
from src.modules.stats.domain import Streak


def _reviews(user_id: UUID, now: datetime) -> Select[datetime]:
    return (
        select(Review.accepted_at)
        .join(SessionCard, SessionCard.id == Review.session_card_id)
        .join(PracticeSession, PracticeSession.id == SessionCard.session_id)
        .where(
            Review.user_id == user_id,
            PracticeSession.user_id == user_id,
            PracticeSession.mode.in_(("forward", "reverse")),
            Review.accepted_at <= now,
        )
    )


async def current_streak(
    session: AsyncSession, user_id: UUID, zone: ZoneInfo, now: datetime
) -> Streak:
    streak = Streak(now.astimezone(zone).date())
    # Bound the first sort even when the planner chooses a hash join. Expand
    # disjoint UTC windows for long runs without imposing a maximum streak.
    end = now
    span = timedelta(days=14)
    while True:
        start = end - span
        query = (
            _reviews(user_id, end)
            .where(Review.accepted_at > start)
            .order_by(Review.accepted_at.desc())
            .execution_options(yield_per=10_000)
        )
        timestamps = await session.stream_scalars(query)
        try:
            async for batch in timestamps.partitions():
                streak.consume(batch, zone)
                if streak.complete_at(batch[-1]):
                    return streak
        finally:
            await timestamps.close()
        if streak.complete_at(start):
            return streak
        end = start
        span *= 8


async def activity_dates(
    session: AsyncSession,
    user_id: UUID,
    zone: ZoneInfo,
    now: datetime,
    month_start: date,
) -> list[date]:
    reviews = _reviews(user_id, now).execution_options(yield_per=10_000)
    last = month_start.replace(day=monthrange(month_start.year, month_start.month)[1])
    # Pad UTC bounds for all offsets, including skipped or repeated local midnights.
    if month_start != date.min:
        lower = datetime.combine(month_start, datetime.min.time(), UTC) - timedelta(days=1)
        reviews = reviews.where(Review.accepted_at >= lower)
    if last != date.max:
        upper = datetime.combine(last, datetime.min.time(), UTC) + timedelta(days=2)
        reviews = reviews.where(Review.accepted_at < upper)

    days: set[date] = set()
    timestamps = await session.stream_scalars(reviews)
    async for batch in timestamps.partitions():
        days.update(at.astimezone(zone).date() for at in batch)
    return sorted(day for day in days if month_start <= day <= last)


async def daily_review_counts(
    session: AsyncSession, user_id: UUID, zone: ZoneInfo, now: datetime
) -> Counter[date]:
    query = _reviews(user_id, now).execution_options(yield_per=10_000)
    counts: Counter[date] = Counter()
    timestamps = await session.stream_scalars(query)
    async for batch in timestamps.partitions():
        counts.update(at.astimezone(zone).date() for at in batch)
    return counts
