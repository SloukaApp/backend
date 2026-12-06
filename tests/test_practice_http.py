from asyncio import gather
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid7

import pytest

from src.modules.decks.models import Card
from src.modules.practice import repository
from tests.decks_support import DecksAPI


async def test_practice_review_lifecycle_and_concurrency(decks_api: DecksAPI) -> None:
    client = decks_api.client
    owner = decks_api.owner
    other = decks_api.other
    unconfirmed = decks_api.unconfirmed
    deck = (await client.post("decks/", headers=owner, json={"name": "Practice"})).json()["id"]
    path = "practice/sessions/"
    start = {"deck_id": deck, "mode": "forward"}
    assert (await client.post(path, headers=owner, json=start)).status_code == 204
    assert (await client.post(path, headers=other, json=start)).status_code == 404
    assert (await client.post(path, headers=unconfirmed, json=start)).status_code == 403
    assert (
        await client.post(path, headers=owner, json=start | {"mode": "random"})
    ).status_code == 422
    await client.post(
        f"decks/{deck}/cards/",
        headers=owner,
        json={"word": "лес", "meanings": [{"definition": "forest"}]},
    )
    forward, reverse = [
        (await client.post(path, headers=owner, json=start | {"mode": mode})).json()
        for mode in ("forward", "reverse")
    ]
    assert forward["cards"][0]["content"] == {"word": "лес", "definitions": ["forest"]}
    assert reverse["mode"] == "reverse"
    endpoint = f"{path}{forward['id']}/answers/"
    payload = {"event_id": str(uuid7()), "session_card_id": forward["cards"][0]["id"], "grade": 4}
    for bad in (True, 4.0, "4", 3):
        assert (
            await client.post(endpoint, headers=owner, json=payload | {"grade": bad})
        ).status_code == 422
    assert (await client.post(endpoint, headers=other, json=payload)).status_code == 404
    reverse_endpoint = f"{path}{reverse['id']}/answers/"
    reverse_payload = payload | {
        "event_id": str(uuid7()),
        "session_card_id": reverse["cards"][0]["id"],
    }
    results = await gather(
        client.post(endpoint, headers=owner, json=payload),
        client.post(endpoint, headers=owner, json=payload),
        client.post(reverse_endpoint, headers=owner, json=reverse_payload),
    )
    assert all(r.status_code == 200 for r in results)
    assert results[0].json() == results[1].json()
    assert sorted([results[0].json()["interval"], results[2].json()["interval"]]) == [1, 6]
    assert (
        await client.post(endpoint, headers=owner, json=payload | {"event_id": str(uuid7())})
    ).status_code == 409
    summary = (await client.get(path + forward["id"], headers=owner)).json()
    assert (summary["finish_reason"], summary["answered"], summary["successful"]) == (
        "completed",
        1,
        1,
    )
    await client.delete(f"decks/{deck}", headers=owner)
    replay = await client.post(endpoint, headers=owner, json=payload)
    assert replay.json() == results[0].json()
    assert (
        await client.post(endpoint, headers=owner, json=payload | {"grade": 1})
    ).status_code == 409
    assert (
        await client.post(endpoint, headers=owner, json=payload | {"event_id": str(uuid7())})
    ).status_code == 404


@pytest.mark.parametrize(("due_count", "expected_new"), [(2, 10), (14, 6)])
async def test_practice_selection_applies_due_and_new_limits(
    decks_api: DecksAPI, due_count: int, expected_new: int
) -> None:
    client = decks_api.client
    owner = decks_api.owner
    sessions = decks_api.sessions
    deck = UUID(
        (await client.post("decks/", headers=owner, json={"name": "Selection"})).json()["id"]
    )
    now = datetime.now(UTC)
    async with sessions.begin() as db:
        for i in range(12):
            db.add(Card(deck_id=deck, word=f"new{i}", created_at=now + timedelta(seconds=i)))
        for i in range(due_count):
            db.add(
                Card(
                    deck_id=deck,
                    word=f"due{i}",
                    is_new=False,
                    next_review_at=now - timedelta(days=i + 1),
                )
            )
        db.add(
            Card(deck_id=deck, word="future", is_new=False, next_review_at=now + timedelta(days=1))
        )
    start = {"deck_id": str(deck), "mode": "forward"}
    session = (await client.post("practice/sessions/", headers=owner, json=start)).json()
    expected = [f"due{i}" for i in reversed(range(due_count))] + [
        f"new{i}" for i in range(expected_new)
    ]
    assert [item["content"]["word"] for item in session["cards"]] == expected


async def test_late_answer_updates_interrupted_session_once(decks_api: DecksAPI) -> None:
    client = decks_api.client
    owner = decks_api.owner
    response = await client.post("decks/", headers=owner, json={"name": "Late answer"})
    assert response.status_code == 201
    deck = response.json()["id"]
    for word in ("first", "second"):
        created = await client.post(
            f"decks/{deck}/cards/",
            headers=owner,
            json={"word": word, "meanings": [{"definition": word}]},
        )
        assert created.status_code == 201

    start = {"deck_id": deck, "mode": "forward"}
    session = (await client.post("practice/sessions/", headers=owner, json=start)).json()
    path = f"practice/sessions/{session['id']}"
    interrupted = (await client.post(path + "/finish", headers=owner)).json()
    assert interrupted["finish_reason"] == "interrupted"
    payload = {"session_card_id": session["cards"][0]["id"], "grade": 2}
    answers = await gather(
        *(
            client.post(
                path + "/answers/", headers=owner, json=payload | {"event_id": str(uuid7())}
            )
            for _ in range(2)
        )
    )
    assert sorted(a.status_code for a in answers) == [200, 409]
    summary = (await client.get(path, headers=owner)).json()
    assert (summary["answered"], summary["successful"], summary["finished_at"]) == (
        1,
        0,
        interrupted["finished_at"],
    )
    active = (await client.post("practice/sessions/", headers=owner, json=start)).json()
    await client.delete(f"decks/{deck}", headers=owner)
    deleted = (await client.get(f"practice/sessions/{active['id']}", headers=owner)).json()
    assert deleted["finish_reason"] == "deck_deleted"
    assert deleted["cards"][0]["card_id"] is None


async def test_answer_rollback_and_openapi(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = decks_api.client
    owner = decks_api.owner
    sessions = decks_api.sessions
    schemas = (await client.get("openapi.json")).json()["components"]["schemas"]
    assert schemas["PracticeMode"]["enum"] == ["forward", "reverse"]
    assert schemas["ReviewGrade"]["enum"] == [1, 2, 4, 5]
    deck = UUID(
        (await client.post("decks/", headers=owner, json={"name": "Rollback"})).json()["id"]
    )
    card_id = uuid7()
    async with sessions.begin() as db:
        db.add(Card(id=card_id, deck_id=deck, word="rollback"))
    session = (
        await client.post(
            "practice/sessions/", headers=owner, json={"deck_id": str(deck), "mode": "forward"}
        )
    ).json()
    path = f"practice/sessions/{session['id']}"
    payload = {"event_id": str(uuid7()), "session_card_id": session["cards"][0]["id"], "grade": 5}
    with monkeypatch.context() as patch:
        patch.setattr(
            repository, "save_review", AsyncMock(side_effect=RuntimeError("write failed"))
        )
        assert (
            await client.post(path + "/answers/", headers=owner, json=payload)
        ).status_code == 500
    async with sessions.begin() as db:
        card = await db.get(Card, card_id)
        assert card is not None
        assert card.is_new
        assert card.repetitions == 0
    assert (await client.get(path, headers=owner)).json()["answered"] == 0
    assert (await client.post(path + "/answers/", headers=owner, json=payload)).status_code == 200


async def test_last_available_card_completes_session_after_deletion(decks_api: DecksAPI) -> None:
    client = decks_api.client
    owner = decks_api.owner
    deck = (await client.post("decks/", headers=owner, json={"name": "Deletion"})).json()["id"]
    for word in ("first", "second"):
        created = await client.post(
            f"decks/{deck}/cards/",
            headers=owner,
            json={"word": word, "meanings": [{"definition": word}]},
        )
        assert created.status_code == 201
    session = (
        await client.post(
            "practice/sessions/", headers=owner, json={"deck_id": deck, "mode": "forward"}
        )
    ).json()
    removed, remaining = session["cards"]
    deleted = await client.delete(f"decks/{deck}/cards/{removed['card_id']}", headers=owner)
    assert deleted.status_code == 204
    path = f"practice/sessions/{session['id']}"
    answer = await client.post(
        path + "/answers/",
        headers=owner,
        json={"event_id": str(uuid7()), "session_card_id": remaining["id"], "grade": 5},
    )
    assert answer.status_code == 200
    summary = (await client.get(path, headers=owner)).json()
    assert summary["finish_reason"] == "completed"
    assert summary["finished_at"] == answer.json()["accepted_at"]
    assert (summary["answered"], summary["successful"]) == (1, 1)
    assert summary["cards"][0]["card_id"] is None
    assert summary["cards"][0]["grade"] is None
