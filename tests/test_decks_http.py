from asyncio import Event, Future, TaskGroup, gather, sleep, timeout
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid7

import httpx
import pytest
from conftest import AuthHeaders, DecksAPI
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.decks import card_repository, repository
from src.modules.decks.dto import UpdateDeckInput
from src.modules.decks.models import Card, CardMeaning, Deck, MeaningExample


async def test_deck_creation_and_rename_enforce_per_owner_names(decks_api: DecksAPI) -> None:
    client, owner, other, _, _ = decks_api
    created = await client.post("decks/", headers=owner, json={"name": " Словы\t"})
    assert created.status_code == 201
    deck_id = created.json()["id"]
    assert UUID(deck_id).version == 7
    assert created.json() == {"id": deck_id, "name": "Словы", "visibility": "private"}

    duplicate = await client.post("decks/", headers=owner, json={"name": "СЛОВЫ"})
    assert duplicate.status_code == 409
    assert (await client.post("decks/", headers=other, json={"name": "словы"})).status_code == 201
    assert (await client.post("decks/", headers=owner, json={"name": "Горад"})).status_code == 201

    path = f"decks/{deck_id}"
    assert (await client.patch(path, headers=owner, json={"name": " горад "})).status_code == 409
    assert (await client.patch(path, headers=other, json={"name": "Вёска"})).status_code == 404
    assert (
        await client.patch(f"decks/{uuid7()}", headers=owner, json={"name": "Вёска"})
    ).status_code == 404

    renamed = await client.patch(path, headers=owner, json={"name": " словы "})
    assert renamed.status_code == 200
    assert renamed.json() == {"id": deck_id, "name": "словы", "visibility": "private"}
    assert (await client.post("decks/", headers=owner, json={"name": "Словы"})).status_code == 409

    assert (await client.patch(path, headers=owner, json={"name": "Вёска"})).status_code == 200
    assert (await client.post("decks/", headers=owner, json={"name": "Словы"})).status_code == 201


async def test_deck_writes_require_a_confirmed_account_and_valid_name(decks_api: DecksAPI) -> None:
    client, owner, _, unconfirmed, _ = decks_api
    assert (await client.post("decks/", json={"name": "Словы"})).status_code == 401
    assert (
        await client.post("decks/", headers=unconfirmed, json={"name": "Словы"})
    ).status_code == 403

    created = await client.post("decks/", headers=owner, json={"name": "Словы"})
    path = f"decks/{created.json()['id']}"
    assert (
        await client.patch(path, headers=unconfirmed, json={"name": "Новае"})
    ).status_code == 403
    for body in (
        {},
        {"name": None},
        {"name": " \t\n"},
        {"name": "a\x00b"},
        {"name": "а" * 101},
        {"name": "Словы", "visibility": "public"},
    ):
        assert (await client.post("decks/", headers=owner, json=body)).status_code == 422
        assert (await client.patch(path, headers=owner, json=body)).status_code == 422

    assert (await client.post("decks/", headers=owner, json={"name": "Словы"})).status_code == 409

    long_name = "а" * 100
    updated = await client.patch(path, headers=owner, json={"name": f" {long_name} "})
    assert updated.status_code == 200
    assert updated.json()["name"] == long_name


async def test_concurrent_creation_with_the_same_name_returns_conflict(decks_api: DecksAPI) -> None:
    client, owner, _, _, _ = decks_api
    first, second = await gather(
        client.post("decks/", headers=owner, json={"name": "Словы"}),
        client.post("decks/", headers=owner, json={"name": "СЛОВЫ"}),
    )
    assert sorted((first.status_code, second.status_code)) == [201, 409]


async def test_list_owned_decks_paginates_and_counts_current_cards(decks_api: DecksAPI) -> None:
    client, owner, other, unconfirmed, sessions = decks_api
    assert (await client.get("decks/")).status_code == 401
    assert (await client.get("decks/", headers=unconfirmed)).status_code == 403
    assert (await client.get("decks/", headers=owner, params={"limit": 0})).status_code == 422
    assert (await client.get("decks/", headers=owner, params={"limit": 51})).status_code == 422

    initially_empty = await client.get("decks/", headers=owner)
    assert initially_empty.json() == {"items": [], "total": 0, "limit": 10, "offset": 0}

    max_page = await client.get("decks/", headers=owner, params={"limit": 50})
    assert max_page.status_code == 200
    assert max_page.json()["limit"] == 50

    populated = await client.post("decks/", headers=owner, json={"name": "Словы"})
    empty = await client.post("decks/", headers=owner, json={"name": "Вёскі"})
    foreign = await client.post("decks/", headers=other, json={"name": "Гарады"})
    assert populated.status_code == empty.status_code == foreign.status_code == 201
    deck_id = UUID(populated.json()["id"])
    now = datetime.now(UTC)
    async with sessions.begin() as session:
        session.add_all(
            [
                Card(deck_id=deck_id, word="Раніца"),
                Card(
                    deck_id=deck_id,
                    word="Вечар",
                    is_new=False,
                    next_review_at=now - timedelta(days=1),
                ),
                Card(
                    deck_id=deck_id,
                    word="Дзень",
                    is_new=False,
                    next_review_at=now + timedelta(days=1),
                ),
                Card(deck_id=UUID(foreign.json()["id"]), word="Ноч"),
            ]
        )

    renamed = await client.patch(f"decks/{deck_id}", headers=owner, json={"name": "Час"})
    assert renamed.status_code == 200
    first = await client.get("decks/", headers=owner, params={"limit": 1})
    assert first.status_code == 200
    assert first.json() == {
        "items": [{**empty.json(), "card_counts": {"total": 0, "new": 0, "due": 0}}],
        "total": 2,
        "limit": 1,
        "offset": 0,
    }
    second = await client.get("decks/", headers=owner, params={"limit": 1, "offset": 1})
    assert second.status_code == 200
    assert second.json() == {
        "items": [{**renamed.json(), "card_counts": {"total": 3, "new": 1, "due": 1}}],
        "total": 2,
        "limit": 1,
        "offset": 1,
    }
    beyond = await client.get("decks/", headers=owner, params={"limit": 1, "offset": 2})
    assert beyond.status_code == 200
    assert beyond.json() == {"items": [], "total": 2, "limit": 1, "offset": 2}


async def _cards_path(client: httpx.AsyncClient, owner: AuthHeaders, name: str) -> str:
    deck = await client.post("decks/", headers=owner, json={"name": name})
    assert deck.status_code == 201
    return f"decks/{deck.json()['id']}/cards/"


async def test_delete_deck_cascades_to_its_cards_and_content(decks_api: DecksAPI) -> None:
    client, owner, other, unconfirmed, sessions = decks_api
    cards_path = await _cards_path(client, owner, "Словы")
    deck_path = cards_path.removesuffix("/cards/")
    deck_id = UUID(deck_path.split("/")[1])
    other_cards_path = await _cards_path(client, owner, "Гарады")
    body = {"word": "Раніца", "meanings": [{"definition": "Пачатак дня.", "examples": ["Раніца."]}]}
    created = await client.post(cards_path, headers=owner, json=body)
    preserved = await client.post(other_cards_path, headers=owner, json=body)
    assert created.status_code == preserved.status_code == 201
    card = created.json()
    meaning = card["meanings"][0]

    assert (await client.delete(deck_path)).status_code == 401
    assert (await client.delete(deck_path, headers=unconfirmed)).status_code == 403
    assert (await client.delete(deck_path, headers=other)).status_code == 404
    assert (await client.get(f"{cards_path}{card['id']}", headers=owner)).status_code == 200

    removed = await client.delete(deck_path, headers=owner)
    assert removed.status_code == 204
    assert removed.content == b""
    assert (await client.delete(deck_path, headers=owner)).status_code == 404
    assert (await client.get(cards_path, headers=owner)).status_code == 404
    assert (
        await client.get(f"{other_cards_path}{preserved.json()['id']}", headers=owner)
    ).status_code == 200
    async with sessions() as session:
        assert await session.get(Deck, deck_id) is None
        assert await session.get(Card, UUID(card["id"])) is None
        assert await session.get(CardMeaning, UUID(meaning["id"])) is None
        assert await session.get(MeaningExample, UUID(meaning["examples"][0]["id"])) is None


async def test_card_content_and_private_note_patches_preserve_ids_and_sm2(
    decks_api: DecksAPI,
) -> None:
    client, owner, _, _, sessions = decks_api
    path = await _cards_path(client, owner, "Словы")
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
    client, owner, other, unconfirmed, _ = decks_api
    path = await _cards_path(client, owner, "Словы")
    sibling_path = await _cards_path(client, owner, "Іншыя")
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
    client, owner, _, _, sessions = decks_api
    path = await _cards_path(client, owner, "Словы")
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


async def test_link_preview_and_independent_private_clones(decks_api: DecksAPI) -> None:
    client, owner, reader, unconfirmed, sessions = decks_api
    cards = await _cards_path(client, owner, "Крыніца")
    path = cards.removesuffix("/cards/")
    deck_id = path.split("/")[-1]
    shared = f"{path}/shared"
    listing = f"{shared}/cards/"
    clone = f"{path}/clone"
    meanings = [
        {"definition": "Першае", "dictionary_name": "ТСБМ", "examples": ["Раз", "Два"]},
        {"definition": "Другое", "examples": []},
    ]
    source = (
        await client.post(cards, headers=owner, json={"word": "Слова", "meanings": meanings})
    ).json()
    detail = listing + source["id"]
    async with sessions.begin() as session:
        await session.execute(
            update(Card)
            .where(Card.id == UUID(source["id"]))
            .values(
                note="Асабістае",
                learned_at=datetime.now(UTC),
                next_review_at=datetime.now(UTC),
                is_new=False,
                repetitions=3,
                interval=7,
                ef=Decimal("2.6"),
            )
        )
    for url in (shared, listing, detail):
        assert (await client.get(url, headers=reader)).status_code == 404
    clone_body = {"name": "Копія"}
    assert (await client.post(clone, headers=reader, json=clone_body)).status_code == 404

    for patch in ({"name": None, "visibility": "by_link"}, {"visibility": None}):
        assert (await client.patch(path, headers=owner, json=patch)).status_code == 422
    schemas = (await client.get("openapi.json")).json()["components"]["schemas"]
    assert schemas["UpdateDeckRequest"]["minProperties"] == 1
    name = "К" * 100
    opened = await client.patch(path, headers=owner, json={"name": name, "visibility": "by_link"})
    assert opened.json() == {"id": deck_id, "name": name, "visibility": "by_link"}
    assert (await client.patch(path, headers=owner, json={"name": name})).json() == opened.json()

    for url in (shared, listing, detail):
        assert (await client.get(url)).status_code == 401
        assert (await client.get(url, headers=unconfirmed)).status_code == 403
    assert (await client.post(clone, json=clone_body)).status_code == 401
    assert (await client.post(clone, headers=unconfirmed, json=clone_body)).status_code == 403
    for body in ({}, {"name": " "}, {"name": "К" * 101}):
        assert (await client.post(clone, headers=reader, json=body)).status_code == 422
    assert (await client.get(shared, headers=reader)).json() == {"id": deck_id, "name": name}
    assert (await client.get(listing, headers=reader)).json()["items"] == [
        {"id": source["id"], "word": "Слова"}
    ]
    assert (await client.get(listing, params={"limit": 1, "offset": 1}, headers=reader)).json() == {
        "items": [],
        "total": 1,
        "limit": 1,
        "offset": 1,
    }
    assert (await client.get(detail, headers=reader)).json() == {
        key: source[key] for key in ("id", "word", "meanings")
    }
    assert (await client.get(cards + source["id"], headers=reader)).status_code == 404
    assert (
        await client.patch(path, headers=reader, json={"visibility": "private"})
    ).status_code == 404
    assert (await client.delete(cards + source["id"], headers=reader)).status_code == 404
    assert (await client.get("decks/", headers=reader)).json()["total"] == 0

    first, second = await gather(
        client.post(clone, headers=reader, json={"name": name}),
        client.post(clone, headers=reader, json={"name": name.lower()}),
    )
    assert sorted((first.status_code, second.status_code)) == [201, 409]
    copied_by_source_name = first if first.status_code == 201 else second
    assert copied_by_source_name.json()["name"] == (
        name if first.status_code == 201 else name.lower()
    )
    another_copy = await client.post(clone, headers=reader, json=clone_body)
    assert another_copy.status_code == 201
    assert another_copy.json()["name"] == clone_body["name"]
    copies = [copied_by_source_name.json(), another_copy.json()]
    assert len({deck_id, *(d["id"] for d in copies)}) == 3
    for copied in copies:
        assert copied["visibility"] == "private"
        copied_cards = f"decks/{copied['id']}/cards/"
        items = (await client.get(copied_cards, headers=reader)).json()["items"]
        assert len(items) == 1
        copied_path = copied_cards + items[0]["id"]
        card = (await client.get(copied_path, headers=reader)).json()
        assert card["id"] != source["id"]
        assert card["word"] == source["word"]
        assert card["note"] is card["learned_at"] is card["next_review_at"] is None
        assert card["is_new"]
        assert card["ef"] == "2.5"
        assert card["interval"] == card["repetitions"] == 0
        assert len(card["meanings"]) == 2
        for old, new in zip(source["meanings"], card["meanings"], strict=True):
            assert old["id"] != new["id"]
            assert (old["definition"], old["dictionary_name"]) == (
                new["definition"],
                new["dictionary_name"],
            )
            for a, b in zip(old["examples"], new["examples"], strict=True):
                assert a["id"] != b["id"]
                assert a["text"] == b["text"]
        assert (await client.get(listing + card["id"], headers=reader)).status_code == 404

    meaning = source["meanings"][0]["id"]
    changed = await client.patch(
        f"{cards}{source['id']}/meanings/{meaning}", headers=owner, json={"definition": "Змена"}
    )
    assert changed.status_code == 200
    closed = await client.patch(path, headers=owner, json={"visibility": "private"})
    assert closed.json() == {"id": deck_id, "name": name, "visibility": "private"}
    for url in (shared, listing, detail):
        assert (await client.get(url, headers=reader)).status_code == 404
    assert (await client.post(clone, headers=reader, json={"name": "Новая"})).status_code == 404
    assert (await client.get("decks/", headers=reader)).json()["total"] == 2
    assert (await client.get(copied_path, headers=reader)).json()["meanings"][0][
        "definition"
    ] == "Першае"
    assert (await client.patch(path, headers=owner, json={"visibility": "by_link"})).is_success
    assert (await client.get(detail, headers=reader)).json()["meanings"][0]["definition"] == "Змена"


async def test_owner_can_clone_shared_deck_with_a_unique_name(decks_api: DecksAPI) -> None:
    client, owner, _, _, _ = decks_api
    cards = await _cards_path(client, owner, "Крыніца")
    path = cards.removesuffix("/cards/")
    clone = f"{path}/clone"
    clone_body = {"name": "Копія"}
    assert (await client.post(clone, headers=owner, json=clone_body)).status_code == 404
    assert (await client.patch(path, headers=owner, json={"visibility": "by_link"})).is_success

    conflict = await client.post(clone, headers=owner, json={"name": "КРЫНІЦА"})
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "A deck with this name already exists"}
    assert (await client.get("decks/", headers=owner)).json()["total"] == 1

    copied = await client.post(clone, headers=owner, json=clone_body)
    assert copied.status_code == 201
    assert copied.json()["id"] != path.split("/")[-1]
    assert copied.json()["name"] == clone_body["name"]
    assert copied.json()["visibility"] == "private"
    assert (await client.get("decks/", headers=owner)).json()["total"] == 2


async def test_clone_serializes_with_revocation(
    decks_api: DecksAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, owner, reader, _, _ = decks_api
    cards = await _cards_path(client, owner, "Спасылка")
    path = cards.removesuffix("/cards/")
    assert (await client.patch(path, headers=owner, json={"visibility": "by_link"})).is_success
    assert (
        await client.get(f"{path}/shared/cards/", params={"limit": 1}, headers=reader)
    ).json() == {
        "items": [],
        "total": 0,
        "limit": 1,
        "offset": 0,
    }
    for word in ("Раз", "Два"):
        assert (
            await client.post(
                cards, headers=owner, json={"word": word, "meanings": [{"definition": word}]}
            )
        ).is_success
    copying = Event()
    revoking: Future[int] = Future()
    copy_content = card_repository.copy_content
    update_owned = repository.update_owned

    async def overlap_copy(session: AsyncSession, source_id: UUID, target_id: UUID) -> None:
        copying.set()
        revoker_pid = await revoking
        # Wait for PostgreSQL itself to confirm the visibility writer is blocked by this clone.
        blocked = text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))")
        while not await session.scalar(blocked, {"pid": revoker_pid}):  # noqa: ASYNC110
            await sleep(0.01)
        await copy_content(session, source_id, target_id)

    async def revoke(
        session: AsyncSession, user_id: UUID, deck_id: UUID, data: UpdateDeckInput
    ) -> Deck | None:
        revoking.set_result(await session.scalar(text("SELECT pg_backend_pid()")))
        return await update_owned(session, user_id, deck_id, data)

    monkeypatch.setattr(card_repository, "copy_content", overlap_copy)
    monkeypatch.setattr(repository, "update_owned", revoke)
    async with timeout(10), TaskGroup() as group:
        cloned = group.create_task(
            client.post(f"{path}/clone", headers=reader, json={"name": "Копія"})
        )
        await copying.wait()
        closed = group.create_task(
            client.patch(path, headers=owner, json={"visibility": "private"})
        )
    assert cloned.result().status_code == 201
    assert closed.result().status_code == 200
    copied_cards = f"decks/{cloned.result().json()['id']}/cards/"
    assert (await client.get(copied_cards, headers=reader)).json()["total"] == 2
    assert (
        await client.post(f"{path}/clone", headers=reader, json={"name": "Новая"})
    ).status_code == 404
    assert (await client.get("decks/", headers=reader)).json()["total"] == 1
