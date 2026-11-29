from asyncio import gather
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from os import getenv
from secrets import token_urlsafe
from unittest.mock import AsyncMock
from uuid import UUID, uuid7

import httpx
import pytest
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src import main
from src.core.config import Settings, get_settings
from src.core.uow import UnitOfWork
from src.modules.auth.domain import encode_access
from src.modules.decks.models import Card, CardMeaning, Deck, MeaningExample
from src.modules.users.dto import CreateUserInput
from src.modules.users.models import User
from src.modules.users.service import UsersService

type AuthHeaders = dict[str, str]
type DecksAPI = tuple[
    httpx.AsyncClient, AuthHeaders, AuthHeaders, AuthHeaders, async_sessionmaker[AsyncSession]
]


@pytest.fixture
async def decks_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[DecksAPI]:
    dsn = getenv("TEST_DATABASE_DSN")
    if not dsn:
        pytest.skip("TEST_DATABASE_DSN must point to a migrated test PostgreSQL database")

    jwt_secret = token_urlsafe(48)
    settings = Settings.model_validate(
        {
            "db": {"dsn": dsn},
            "redis": {"dsn": "redis://localhost:6379"},
            "auth": {"jwt_secret": jwt_secret, "confirmation_secret": token_urlsafe(32)},
        }
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    app = main.create_app()
    app.dependency_overrides[get_settings] = lambda: settings

    def headers(user_id: UUID) -> AuthHeaders:
        token = encode_access(user_id, uuid7(), jwt_secret, datetime.now(UTC))
        return {"Authorization": f"Bearer {token}"}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver/api/v1/") as client,
    ):
        monkeypatch.setattr(app.state.redis, "eval", AsyncMock(return_value=0))
        sessions = app.state.session_factory
        uow = UnitOfWork(sessions)
        users = UsersService(uow)
        user_ids: list[UUID] = []
        async with uow:
            for confirmed in (True, True, False):
                account = await users.create_user(
                    CreateUserInput(
                        email=f"decks-{uuid7()}@example.test",
                        password="test-password",
                        consent=True,
                        consent_version="test",
                    )
                )
                if confirmed:
                    await users.confirm_email(account.id)
                user_ids.append(account.id)

        try:
            yield client, headers(user_ids[0]), headers(user_ids[1]), headers(user_ids[2]), sessions
        finally:
            async with sessions.begin() as session:
                await session.execute(delete(Deck).where(Deck.user_id.in_(user_ids)))
                await session.execute(delete(User).where(User.id.in_(user_ids)))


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
