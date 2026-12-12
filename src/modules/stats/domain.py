from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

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
