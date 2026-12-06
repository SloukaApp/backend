from asyncio import gather
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid7

from sqlalchemy import update

from src.modules.decks.models import Card, CardMeaning, MeaningExample
from tests.decks_support import DecksAPI, create_deck_cards_path


async def test_card_content_and_private_note_patches_preserve_ids_and_sm2(
    decks_api: DecksAPI,
) -> None:
    client = decks_api.client
    owner = decks_api.owner
    sessions = decks_api.sessions
    path = await create_deck_cards_path(client, owner, "Словы")
    created = await client.post(
        path,
        headers=owner,
        json={
            "word": "Замак",
            "meanings": [
                {
                    "definition": "Палац або крэпасць.",
                    "dictionary_name": "ТСБМ",
                    "examples": ["Стары замак.", "Нясвіжскі замак."],
                },
                {
                    "definition": "Прылада для замыкання.",
                    "dictionary_name": "ТСБЛМ",
                    "examples": ["Замок на дзвярах."],
                },
                {"definition": "Асабістае тлумачэнне."},
            ],
        },
    )
    assert created.status_code == 201, created.text
    original = created.json()
    card_id = UUID(original["id"])
    assert card_id.version == 7
    assert original["word"] == "Замак"
    assert original["note"] is None
    assert original["ef"] == "2.5"
    assert original["interval"] == original["repetitions"] == 0
    assert original["is_new"] is True
    assert original["next_review_at"] is original["learned_at"] is None
    first, second, third = original["meanings"]
    assert [first["dictionary_name"], second["dictionary_name"], third["dictionary_name"]] == [
        "ТСБМ",
        "ТСБЛМ",
        None,
    ]
    assert [item["text"] for item in first["examples"]] == ["Стары замак.", "Нясвіжскі замак."]
    assert second["examples"][0]["text"] == "Замок на дзвярах."
    assert third["examples"] == []
    assert UUID(first["id"]).version == UUID(first["examples"][0]["id"]).version == 7
    card_path = f"{path}{card_id}"
    assert (await client.get(card_path, headers=owner)).json() == original

    learned_at = datetime(2026, 11, 20, tzinfo=UTC)
    next_review_at = learned_at + timedelta(days=6)
    async with sessions.begin() as session:
        await session.execute(
            update(Card)
            .where(Card.id == card_id)
            .values(
                ef=Decimal("2.6"),
                interval=6,
                repetitions=2,
                is_new=False,
                learned_at=learned_at,
                next_review_at=next_review_at,
            )
        )
    before = (await client.get(card_path, headers=owner)).json()
    assert before["ef"] == "2.6"
    assert before["interval"] == 6
    assert before["repetitions"] == 2
    assert before["is_new"] is False
    assert before["learned_at"] is not None
    assert before["next_review_at"] is not None

    meaning_path = f"{card_path}/meanings/{first['id']}"
    edited = await client.patch(meaning_path, headers=owner, json={"definition": "Крэпасць."})
    first = {**first, "definition": "Крэпасць."}
    assert edited.status_code == 200
    assert edited.json() == first
    example, sibling = first["examples"]
    example_path = f"{meaning_path}/examples/{example['id']}"
    edited_example = await client.patch(example_path, headers=owner, json={"text": "Вялікі замак."})
    assert edited_example.status_code == 200
    example = {**example, "text": "Вялікі замак."}
    assert edited_example.json() == example

    note = "  # Заўвага\n\n**Запомніць**  \n"
    note_path = f"{card_path}/note"
    saved = await client.patch(note_path, headers=owner, json={"note": note})
    assert saved.status_code == 200
    assert saved.json() == {"note": note}
    expected = {**before, "meanings": [{**first, "examples": [example, sibling]}, second, third]}
    assert (await client.get(card_path, headers=owner)).json() == {**expected, "note": note}
    cleared = await client.patch(note_path, headers=owner, json={"note": None})
    assert cleared.status_code == 200
    assert cleared.json() == {"note": None}
    assert (await client.get(card_path, headers=owner)).json() == expected

    assert (await client.delete(meaning_path, headers=owner)).status_code == 405
    for removed, remaining in ((example, [sibling]), (sibling, [])):
        route = f"{meaning_path}/examples/{removed['id']}"
        response = await client.delete(route, headers=owner)
        assert response.status_code == 204
        assert response.content == b""
        assert (await client.delete(route, headers=owner)).status_code == 404
        assert (await client.get(card_path, headers=owner)).json() == {
            **expected,
            "meanings": [{**first, "examples": remaining}, second, third],
        }


async def test_card_paths_enforce_ownership_and_each_parent_id(decks_api: DecksAPI) -> None:
    client = decks_api.client
    owner = decks_api.owner
    other = decks_api.other
    unconfirmed = decks_api.unconfirmed
    path = await create_deck_cards_path(client, owner, "Словы")
    sibling_path = await create_deck_cards_path(client, owner, "Іншыя")
    body = {
        "word": "Замак",
        "meanings": [
            {"definition": "Крэпасць.", "examples": ["Стары замак."]},
            {"definition": "Засаўка.", "examples": ["Дзвярная засаўка."]},
        ],
    }
    first = await client.post(path, headers=owner, json=body)
    second = await client.post(path, headers=owner, json={**body, "word": "Горад"})
    assert first.status_code == second.status_code == 201
    card, other_card = first.json(), second.json()
    meaning, sibling = card["meanings"]
    example = meaning["examples"][0]
    card_path = f"{path}{card['id']}"
    meaning_path = f"{card_path}/meanings/{meaning['id']}"
    example_path = f"{meaning_path}/examples/{example['id']}"

    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers=unconfirmed)).status_code == 403
    for method, route, payload in (
        ("GET", path, None),
        ("POST", path, body),
        ("GET", card_path, None),
        ("PATCH", meaning_path, {"definition": "Іншае."}),
        ("PATCH", example_path, {"text": "Іншае."}),
        ("PATCH", f"{card_path}/note", {"note": "Іншае."}),
        ("DELETE", example_path, None),
        ("DELETE", card_path, None),
    ):
        assert (await client.request(method, route, headers=other, json=payload)).status_code == 404
        if route != path:
            wrong_deck = route.replace(path, sibling_path, 1)
            assert (
                await client.request(method, wrong_deck, headers=owner, json=payload)
            ).status_code == 404

    for route, payload in (
        (f"{path}{other_card['id']}/meanings/{meaning['id']}", {"definition": "Іншае."}),
        (f"{card_path}/meanings/{sibling['id']}/examples/{example['id']}", {"text": "Іншае."}),
        (f"{card_path}/meanings/{uuid7()}", {"definition": "Іншае."}),
        (f"{meaning_path}/examples/{uuid7()}", {"text": "Іншае."}),
    ):
        assert (await client.patch(route, headers=owner, json=payload)).status_code == 404
    for wrong_parent in (
        example_path.replace(card["id"], other_card["id"]),
        example_path.replace(meaning["id"], sibling["id"]),
    ):
        assert (await client.delete(wrong_parent, headers=owner)).status_code == 404
    for blank in ("", " \t\n"):
        assert (
            await client.patch(meaning_path, headers=owner, json={"definition": blank})
        ).status_code == 422
        assert (
            await client.patch(example_path, headers=owner, json={"text": blank})
        ).status_code == 422
    assert (await client.patch(f"{card_path}/note", headers=owner, json={})).status_code == 422
    assert (await client.get(card_path, headers=owner)).json() == card


async def test_cards_pagination_duplicate_conflict_legacy_rows_and_deletion(
    decks_api: DecksAPI,
) -> None:
    client = decks_api.client
    owner = decks_api.owner
    sessions = decks_api.sessions
    path = await create_deck_cards_path(client, owner, "Словы")
    deck_id = UUID(path.split("/")[1])
    initially_empty = await client.get(path, headers=owner)
    assert initially_empty.status_code == 200
    assert initially_empty.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}
    assert (await client.get(path, headers=owner, params={"limit": 0})).status_code == 422
    assert (await client.get(path, headers=owner, params={"offset": -1})).status_code == 422
    assert (await client.get(path, headers=owner, params={"offset": 2**63})).status_code == 422
    assert (await client.get(f"decks/{uuid7()}/cards/", headers=owner)).status_code == 404

    async with sessions.begin() as session:
        legacy = Card(
            deck_id=deck_id,
            word="Дзень",
            is_new=False,
            next_review_at=datetime.now(UTC) - timedelta(days=1),
        )
        session.add(legacy)
    legacy_path = f"{path}{legacy.id}"
    read_legacy = await client.get(legacy_path, headers=owner)
    assert read_legacy.status_code == 200
    assert read_legacy.json()["meanings"] == []
    assert read_legacy.json()["is_new"] is False

    body = {"word": "Раніца", "meanings": [{"definition": "Пачатак дня.", "examples": ["Раніца."]}]}
    for invalid in (
        [],
        [{"definition": "Добрае значэнне."}, {"definition": ""}],
        [{"definition": "Пачатак дня.", "examples": ["Сапраўдны прыклад.", "   "]}],
    ):
        assert (
            await client.post(path, headers=owner, json={**body, "meanings": invalid})
        ).status_code == 422
    assert (await client.get(path, headers=owner)).json()["total"] == 1

    first, second = await gather(
        client.post(path, headers=owner, json=body),
        client.post(path, headers=owner, json={**body, "word": "РАНІЦА"}),
    )
    created, conflict = sorted((first, second), key=lambda response: response.status_code)
    assert created.status_code == 201
    assert conflict.status_code == 409
    card = created.json()
    assert card["word"].lower() == "раніца"

    for offset, ids in ((0, [card["id"]]), (1, [str(legacy.id)]), (2, [])):
        page = await client.get(path, headers=owner, params={"limit": 1, "offset": offset})
        assert page.status_code == 200
        assert page.json()["total"] == 2
        assert page.json()["limit"] == 1
        assert page.json()["offset"] == offset
        assert [item["id"] for item in page.json()["items"]] == ids

    counts = (await client.get("decks/", headers=owner)).json()["items"][0]["card_counts"]
    assert counts == {"total": 2, "new": 1, "due": 1}

    card_path = f"{path}{card['id']}"
    removed = await client.delete(card_path, headers=owner)
    assert removed.status_code == 204
    assert removed.content == b""
    assert (await client.get(card_path, headers=owner)).status_code == 404
    assert (await client.delete(card_path, headers=owner)).status_code == 404
    remaining = (await client.get(path, headers=owner)).json()
    assert remaining["total"] == 1
    assert [item["id"] for item in remaining["items"]] == [str(legacy.id)]
    counts = (await client.get("decks/", headers=owner)).json()["items"][0]["card_counts"]
    assert counts == {"total": 1, "new": 0, "due": 1}
    meaning = card["meanings"][0]
    async with sessions() as session:
        assert await session.get(CardMeaning, UUID(meaning["id"])) is None
        assert await session.get(MeaningExample, UUID(meaning["examples"][0]["id"])) is None
