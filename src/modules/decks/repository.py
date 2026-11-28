from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.decks.dto import UpdateDeckInput
from src.modules.decks.errors import (
    DeckNameConflictError,
    DeckOwnerNotFoundError,
    InvalidDeckNameError,
)
from src.modules.decks.models import DECK_NAME_INDEX, Deck


async def _flush(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        original = exc.orig
        state = getattr(original, "sqlstate", None)
        constraint = getattr(getattr(original, "__cause__", None), "constraint_name", None)
        if state == "23505" and constraint == DECK_NAME_INDEX:
            raise DeckNameConflictError from exc
        if state == "23503" and constraint == "fk_decks_user_id_users":
            raise DeckOwnerNotFoundError from exc
        if state == "23514" and constraint == "ck_decks_name_nonempty":
            raise InvalidDeckNameError from exc
        raise


async def insert(session: AsyncSession, user_id: UUID, name: str) -> Deck:
    deck = Deck(user_id=user_id, name=name)
    session.add(deck)
    await _flush(session)
    return deck


async def update_owned(
    session: AsyncSession, user_id: UUID, deck_id: UUID, data: UpdateDeckInput
) -> Deck | None:
    statement = (
        select(Deck)
        .where(Deck.id == deck_id, Deck.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    deck = await session.scalar(statement)
    if deck is None:
        return None

    if data.name is not None:
        deck.name = data.name
    await _flush(session)
    return deck
