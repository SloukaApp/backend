from datetime import datetime
from unittest.mock import Mock
from uuid import uuid7

import pytest

from src.modules.practice import service as practice
from src.modules.stats import service as stats
from tests.decks_support import DecksAPI

STREAK = "stats/streak"
CALENDAR = "stats/calendar"


def set_time(monkeypatch: pytest.MonkeyPatch, instant: str) -> None:
    clock = Mock()
    clock.now.return_value = datetime.fromisoformat(instant + "+00:00")
    monkeypatch.setattr(stats, "datetime", clock)
    monkeypatch.setattr(practice, "datetime", clock)


async def set_zone(api: DecksAPI, zone: str | None) -> None:
    result = await api.client.patch("users/me", headers=api.owner, json={"timezone": zone})
    assert result.status_code == 200
    assert result.json()["timezone"] == zone


async def start(api: DecksAPI, mode: str, count: int) -> tuple[str, str, list[dict[str, str]]]:
    client, headers = api.client, api.owner
    created = await client.post("decks/", headers=headers, json={"name": f"Stats {mode}"})
    assert created.status_code == 201
    deck = created.json()["id"]
    for i in range(count):
        card = await client.post(
            f"decks/{deck}/cards/",
            headers=headers,
            json={"word": f"word{i}", "meanings": [{"definition": "example"}]},
        )
        assert card.status_code == 201
    response = await client.post(
        "practice/sessions/", headers=headers, json={"deck_id": deck, "mode": mode}
    )
    assert response.status_code == 201
    session = response.json()
    return f"decks/{deck}", f"practice/sessions/{session['id']}", session["cards"]


async def test_stats_contract(decks_api: DecksAPI) -> None:
    api = decks_api
    client = api.client
    paths = (await client.get("openapi.json")).json()["paths"]
    assert "/api/v1/stats/summary" not in paths
    for route in (STREAK, CALENDAR):
        params = {"year": 2026, "month": 1} if route == CALENDAR else {}
        assert (await client.get(route, params=params)).status_code == 401
        assert (await client.get(route, headers=api.unconfirmed, params=params)).status_code == 403
        responses = paths[f"/api/v1/{route}"]["get"]["responses"]
        errors = {"401", "403", "429", "500", "503"}
        if route == CALENDAR:
            errors.add("422")
        for code in errors:
            schema = responses[code]["content"]["application/json"]["schema"]
            assert schema["$ref"] == "#/components/schemas/ErrorResponse"
    for query in (
        "year=2026",
        "month=2",
        "year=0&month=1",
        "year=10000&month=1",
        "year=2026&month=0",
        "year=2026&month=13",
        "year=x&month=1",
    ):
        result = await client.get(f"{CALENDAR}?{query}", headers=api.owner)
        assert result.status_code == 422
    for year, month in ((1, 1), (9999, 12)):
        response = await client.get(
            CALENDAR, headers=api.owner, params={"year": year, "month": month}
        )
        assert response.json()["active_dates"] == []


async def test_activity_visible_from_exact_acceptance_time(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = decks_api
    set_time(monkeypatch, "2026-07-01T13:00")
    _, session, cards = await start(api, "forward", 2)
    set_time(monkeypatch, "2026-07-01T15:00")
    answer = {"event_id": str(uuid7()), "session_card_id": cards[0]["id"], "grade": 4}
    accepted = await api.client.post(session + "/answers/", headers=api.owner, json=answer)
    assert accepted.status_code == 200
    assert datetime.fromisoformat(accepted.json()["accepted_at"]) == datetime.fromisoformat(
        "2026-07-01T15:00Z"
    )

    for clock, length, active, dates in [
        ("14:00", 0, False, []),
        ("15:00", 1, True, ["2026-07-01"]),
    ]:
        set_time(monkeypatch, f"2026-07-01T{clock}")
        streak = await api.client.get(STREAK, headers=api.owner)
        calendar = await api.client.get(CALENDAR + "?year=2026&month=7", headers=api.owner)
        assert streak.status_code == calendar.status_code == 200
        assert streak.json()["current_streak"] == length
        assert streak.json()["active_today"] is active
        assert calendar.json()["active_dates"] == dates


async def test_streak_across_midnight_and_replay(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = decks_api
    client, headers = api.client, api.owner
    set_time(monkeypatch, "2026-12-31T23:59")
    deck, session, cards = await start(api, "reverse", 4)
    empty = {
        "current_streak": 0,
        "active_today": False,
        "today": "2026-12-31",
        "timezone": "UTC",
    }
    assert (await client.get(STREAK, headers=headers)).json() == empty
    endpoint = session + "/answers/"
    first = {"event_id": str(uuid7()), "session_card_id": cards[0]["id"], "grade": 1}
    assert (await client.post(endpoint, headers=headers, json=first)).status_code == 200
    assert (await client.get(STREAK, headers=headers)).json() == empty | {
        "current_streak": 1,
        "active_today": True,
    }
    assert (await client.get(STREAK, headers=api.other)).json() == empty
    other_calendar = await client.get(CALENDAR + "?year=2026&month=12", headers=api.other)
    assert other_calendar.status_code == 200
    assert other_calendar.json()["active_dates"] == []

    set_time(monkeypatch, "2027-01-01T00:01")
    assert (await client.post(endpoint, headers=headers, json=first)).status_code == 200
    assert (await client.get(STREAK, headers=headers)).json() == empty | {
        "current_streak": 1,
        "today": "2027-01-01",
    }
    for index in (1, 2):
        payload = {"event_id": str(uuid7()), "session_card_id": cards[index]["id"], "grade": 2}
        assert (await client.post(endpoint, headers=headers, json=payload)).status_code == 200
    assert (await client.post(session + "/finish", headers=headers)).status_code == 200
    assert (await client.delete(deck, headers=headers)).is_success
    assert (await client.post(endpoint, headers=headers, json=first)).status_code == 200
    january = CALENDAR + "?year=2027&month=1"
    assert (await client.get(january, headers=headers)).json() == {
        "year": 2027,
        "month": 1,
        "today": "2027-01-01",
        "timezone": "UTC",
        "active_dates": ["2027-01-01"],
    }
    assert (await client.get(STREAK, headers=headers)).json()["current_streak"] == 2
    assert (await client.get("users/me", headers=headers)).json()["timezone"] is None
    await set_zone(api, "Europe/Minsk")
    assert (await client.get(STREAK, headers=headers)).json() == {
        "current_streak": 1,
        "active_today": True,
        "today": "2027-01-01",
        "timezone": "Europe/Minsk",
    }
    await set_zone(api, None)
    set_time(monkeypatch, "2027-01-03T00:00")
    assert (await client.get(STREAK, headers=headers)).json() == empty | {
        "today": "2027-01-03",
    }


@pytest.mark.parametrize(
    ("zone", "instants", "expected"),
    [
        ("America/Havana", ["2026-11-01T04:30"], ["2026-11-01"]),
        ("America/Havana", ["2026-11-01T05:30"], ["2026-11-01"]),
        ("America/New_York", ["2026-03-08T04:30"], ["2026-03-07"]),
        ("America/New_York", ["2026-03-09T04:30"], ["2026-03-09"]),
        ("America/New_York", ["2026-11-01T04:30"], ["2026-11-01"]),
        ("America/New_York", ["2026-11-02T04:30"], ["2026-11-01"]),
        ("Europe/Minsk", ["2024-02-28T20:59", "2024-02-28T21:00"], ["2024-02-28", "2024-02-29"]),
    ],
)
async def test_local_month_and_late_answers(
    decks_api: DecksAPI,
    monkeypatch: pytest.MonkeyPatch,
    zone: str,
    instants: list[str],
    expected: list[str],
) -> None:
    api = decks_api
    client, headers = api.client, api.owner
    await set_zone(api, zone)
    set_time(monkeypatch, "2024-01-01T00:00")
    _, session, cards = await start(api, "forward", len(instants))
    finished = await client.post(session + "/finish", headers=headers)
    assert finished.status_code == 200
    assert finished.json()["finish_reason"] == "interrupted"
    assert finished.json()["finished_at"] is not None
    for instant, card in zip(instants, cards, strict=True):
        set_time(monkeypatch, instant)
        payload = {"event_id": str(uuid7()), "session_card_id": card["id"], "grade": 5}
        assert (
            await client.post(session + "/answers/", headers=headers, json=payload)
        ).status_code == 200
    year, month, _ = map(int, expected[0].split("-"))
    for number, dates in [(month - 1, []), (month, expected), (month + 1, [])]:
        response = await client.get(
            CALENDAR, headers=headers, params={"year": year, "month": number}
        )
        assert response.status_code == 200
        assert response.json()["timezone"] == zone
        assert response.json()["active_dates"] == dates
        assert response.json()["today"] == expected[-1]


async def test_multiple_sessions_share_one_local_day(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = decks_api
    client, headers = api.client, api.owner
    set_time(monkeypatch, "2026-11-01T04:30")
    await set_zone(api, "America/Havana")
    for mode, instant in (("forward", "04:30"), ("reverse", "05:30")):
        set_time(monkeypatch, f"2026-11-01T{instant}")
        _, session, cards = await start(api, mode, 1)
        answer = {"event_id": str(uuid7()), "session_card_id": cards[0]["id"], "grade": 4}
        result = await client.post(session + "/answers/", headers=headers, json=answer)
        assert result.status_code == 200
        streak = (await client.get(STREAK, headers=headers)).json()
        assert streak["current_streak"] == 1
        assert streak["active_today"] is True
        month = await client.get(CALENDAR + "?year=2026&month=11", headers=headers)
        assert month.json()["active_dates"] == ["2026-11-01"]


@pytest.mark.parametrize(
    ("zone", "today", "dates"),
    [
        ("US/Eastern", "2026-07-01", ["2026-07-01"]),
        ("CET", "2026-07-02", ["2026-07-01", "2026-07-02"]),
    ],
)
async def test_profile_timezone_applies_to_clock_and_history(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch, zone: str, today: str, dates: list[str]
) -> None:
    api = decks_api
    await set_zone(api, zone)
    set_time(monkeypatch, "2026-07-01T03:30")
    _, session, cards = await start(api, "forward", 2)
    for instant, card in zip(["2026-07-01T03:30", "2026-07-01T22:30"], cards, strict=True):
        set_time(monkeypatch, instant)
        answer = {"event_id": str(uuid7()), "session_card_id": card["id"], "grade": 4}
        result = await api.client.post(session + "/answers/", headers=api.owner, json=answer)
        assert result.status_code == 200
    streak = await api.client.get(STREAK, headers=api.owner)
    calendar = await api.client.get(CALENDAR + "?year=2026&month=7", headers=api.owner)
    assert (streak.status_code, calendar.status_code) == (200, 200)
    assert streak.json() == {
        "today": today,
        "timezone": zone,
        "active_today": True,
        "current_streak": 2,
    }
    assert calendar.json() == {
        "today": today,
        "timezone": zone,
        "year": 2026,
        "month": 7,
        "active_dates": dates,
    }


@pytest.mark.parametrize(
    ("zone", "instant", "local_day"),
    [
        ("Europe/Minsk", "2026-12-31T21:00", "2027-01-01"),
        ("America/New_York", "2027-01-01T01:00", "2026-12-31"),
    ],
)
async def test_month_boundary_in_profile_timezone(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch, zone: str, instant: str, local_day: str
) -> None:
    api = decks_api
    await set_zone(api, zone)
    set_time(monkeypatch, instant)
    _, session, cards = await start(api, "forward", 1)
    answer = {"event_id": str(uuid7()), "session_card_id": cards[0]["id"], "grade": 4}
    result = await api.client.post(session + "/answers/", headers=api.owner, json=answer)
    assert result.status_code == 200
    for clock, today in [(instant, local_day), ("2027-05-01T12:00", "2027-05-01")]:
        set_time(monkeypatch, clock)
        for year, month in [(2026, 12), (2027, 1)]:
            response = await api.client.get(
                CALENDAR, headers=api.owner, params={"year": year, "month": month}
            )
            assert response.status_code == 200
            assert response.json() == {
                "year": year,
                "month": month,
                "today": today,
                "timezone": zone,
                "active_dates": [local_day] if local_day.startswith(f"{year}-{month:02}") else [],
            }


async def test_streak_spans_query_windows(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = decks_api
    for index, mode in enumerate(("forward", "reverse")):
        set_time(monkeypatch, f"2026-05-{1 + index * 8:02}T12:00")
        _, session, cards = await start(api, mode, 8)
        for day, card in enumerate(cards, start=1 + index * 8):
            set_time(monkeypatch, f"2026-05-{day:02}T12:00")
            answer = {"event_id": str(uuid7()), "session_card_id": card["id"], "grade": 4}
            result = await api.client.post(session + "/answers/", headers=api.owner, json=answer)
            assert result.status_code == 200

    # May 2 is exactly on the lower bound of the first 14-day interval.
    response = await api.client.get(STREAK, headers=api.owner)
    assert response.json() == {
        "today": "2026-05-16",
        "current_streak": 16,
        "active_today": True,
        "timezone": "UTC",
    }
