from asyncio import gather
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from os import getenv
from secrets import token_urlsafe
from unittest.mock import AsyncMock
from uuid import UUID, uuid7

import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src import main
from src.core.config import Settings, get_settings
from src.core.uow import UnitOfWork
from src.modules.auth.domain import encode_access
from src.modules.decks.models import Card, Deck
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
