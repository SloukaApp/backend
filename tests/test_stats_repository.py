from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid7
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncScalarResult, AsyncSession

from src.modules.stats.repository import current_streak


async def test_streak_closes_cursor_without_reading_past_confirmed_gap() -> None:
    now = datetime(2026, 7, 10, 15, tzinfo=UTC)

    async def batches() -> AsyncIterator[list[datetime]]:
        yield [now, now - timedelta(days=1)]
        yield [now - timedelta(days=6)]
        pytest.fail("Read another batch after the gap was established")

    cursor = Mock(spec=AsyncScalarResult)
    cursor.partitions.side_effect = batches
    session = Mock(spec=AsyncSession)
    session.stream_scalars.return_value = cursor

    result = await current_streak(session, uuid7(), ZoneInfo("UTC"), now)

    assert (result.length, result.active_today) == (2, True)
    session.stream_scalars.assert_awaited_once()
    cursor.close.assert_awaited_once()
