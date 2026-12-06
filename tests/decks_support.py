from dataclasses import dataclass

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type AuthHeaders = dict[str, str]


@dataclass(frozen=True)
class DecksAPI:
    client: httpx.AsyncClient
    owner: AuthHeaders
    other: AuthHeaders
    unconfirmed: AuthHeaders
    sessions: async_sessionmaker[AsyncSession]


async def create_deck_cards_path(client: httpx.AsyncClient, owner: AuthHeaders, name: str) -> str:
    deck = await client.post("decks/", headers=owner, json={"name": name})
    assert deck.status_code == 201
    return f"decks/{deck.json()['id']}/cards/"
