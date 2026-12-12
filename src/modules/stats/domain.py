from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from src.modules.stats.dto import StatsSummary

_DAY = timedelta(days=1)


class Streak:
    """Track consecutive days before today and today's activity independently."""

    def __init__(self, today: date) -> None:
        self.today = today
        self.active_today = False
        self._missing = today - _DAY
        self._pending: set[date] = set()

    @property
    def length(self) -> int:
        return (self.today - self._missing).days - 1 + int(self.active_today)

    def consume(self, batch: Sequence[datetime], zone: ZoneInfo) -> None:
        """Record activity, including dates observed out of order during a clock change."""
        for instant in batch:
            day = instant.astimezone(zone).date()
            if day == self.today:
                self.active_today = True
            elif day <= self._missing:
                self._pending.add(day)
                while self._missing in self._pending:
                    self._pending.remove(self._missing)
                    self._missing -= _DAY

    def complete_at(self, oldest: datetime) -> bool:
        """Can we rule out the missing day after scanning back to this instant?"""
        # Local dates can move backwards across midnight. Every UTC offset is
        # strictly less than a day, so even the largest one can no longer reach D
        # once we pass midnight UTC at the start of D - 1.
        return oldest.astimezone(UTC).date() < self._missing - _DAY


def summarize(reviews: Mapping[date, int], today: date, timezone: str) -> StatsSummary:
    yesterday = today - _DAY
    monday = today - timedelta(days=today.weekday())
    next_monday = monday + timedelta(days=7)
    weekly = monthly = best = current = run = 0
    previous: date | None = None
    # A midnight rollback can put an already accepted review on tomorrow's local date.
    for day in sorted(reviews):
        run = run + 1 if previous is not None and day - previous == _DAY else 1
        previous = day
        best = max(best, run)
        if day in (yesterday, today):
            current = run
        if monday <= day < next_monday:
            weekly += reviews[day]
        if day.year == today.year and day.month == today.month:
            monthly += reviews[day]

    return StatsSummary(
        current_streak=current,
        best_streak=best,
        active_today=today in reviews,
        today=today,
        timezone=timezone,
        reviews_this_week=weekly,
        reviews_this_month=monthly,
    )
