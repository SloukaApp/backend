from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.modules.stats.domain import Streak


@pytest.mark.parametrize(
    ("days", "today", "expected"),
    [
        ([], 12, (0, False)),
        ([9, 10, 11], 12, (3, False)),
        ([9, 10, 11, 12], 12, (4, True)),
        ([9, 10, 11], 13, (0, False)),
        ([1, 2, 3, 4, 9, 10], 11, (2, False)),
        ([1, 2, 3, 4, 9, 10, 12], 12, (1, True)),
    ],
)
def test_current_streak(days: list[int], today: int, expected: tuple[int, bool]) -> None:
    streak = Streak(date(2026, 12, today))
    for day in reversed(days):
        instant = datetime(2026, 12, day, tzinfo=UTC)
        streak.consume([instant], ZoneInfo("UTC"))
        if streak.complete_at(instant):
            break
    assert (streak.length, streak.active_today) == expected


def test_midnight_rollback_can_fill_apparent_gap_in_next_batch() -> None:
    zone = ZoneInfo("America/St_Johns")
    # In descending UTC order the local dates are Oct 31, Nov 1, Oct 31.
    streak = Streak(date(2009, 11, 2))
    first = datetime(2009, 11, 1, 2, 31, tzinfo=UTC)
    streak.consume([first], zone)
    assert not streak.complete_at(first)
    streak.consume([datetime(2009, 11, 1, 2, 30, tzinfo=UTC)], zone)
    streak.consume(
        [datetime(2009, 11, 1, 2, 29, tzinfo=UTC), datetime(2009, 10, 1, tzinfo=UTC)], zone
    )
    assert streak.complete_at(datetime(2009, 10, 1, tzinfo=UTC))
    assert (streak.length, streak.active_today) == (2, False)


def test_local_date_ahead_of_today_during_rollback() -> None:
    streak = Streak(date(2009, 10, 31))
    streak.consume([datetime(2009, 11, 1, 2, 30, tzinfo=UTC)], ZoneInfo("America/St_Johns"))
    assert (streak.length, streak.active_today) == (0, False)


@pytest.mark.parametrize(
    "zone_name", ["UTC", "CET", "US/Eastern", "Pacific/Apia", "Asia/Kathmandu"]
)
@pytest.mark.parametrize("batch_size", [1, 7, 256])
def test_matches_full_history(zone_name: str, batch_size: int) -> None:
    zone = ZoneInfo(zone_name)
    now = datetime(2013, 2, 10, 21, tzinfo=UTC)
    today = now.astimezone(zone).date()
    history = [now - timedelta(hours=hour) for hour in range(0, 24000, 11)]
    history = [instant for instant in history if (now - instant).days != 800 for _ in range(2)]
    dates = {instant.astimezone(zone).date() for instant in history}
    day = today if today in dates else today - timedelta(days=1)
    length = 0
    while day in dates:
        length += 1
        day -= timedelta(days=1)

    streak = Streak(today)
    for i in range(0, len(history), batch_size):
        batch = history[i : i + batch_size]
        streak.consume(batch, zone)
        if streak.complete_at(batch[-1]):
            break
    assert (streak.length, streak.active_today) == (length, today in dates)
