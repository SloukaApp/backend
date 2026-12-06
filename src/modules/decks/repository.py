from uuid import UUID

from sqlalchemy import delete, func, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db import constraint_details
from src.modules.decks.domain import DeckVisibility
from src.modules.decks.dto import CardCounts, DeckListItem, SharedDeckResult, UpdateDeckInput
from src.modules.decks.errors import (
    DeckNameConflictError,
    DeckOwnerNotFoundError,
    InvalidDeckNameError,
)
from src.modules.decks.models import DECK_NAME_INDEX, Card, Deck


async def list_owned(
    session: AsyncSession, user_id: UUID, limit: int, offset: int
) -> tuple[list[DeckListItem], int]:
    page = (
        select(
            Deck.id, Deck.name, Deck.visibility, Deck.created_at, func.count().over().label("total")
        )
        .where(Deck.user_id == user_id)
        .order_by(Deck.created_at.desc(), Deck.id.desc())
        .limit(limit)
        .offset(offset)
        .subquery()
    )
    counts = (
        select(
            func.count().label("cards"),
            func.count().filter(Card.is_new).label("new"),
            func.count()
            .filter(Card.is_new.is_(False), Card.next_review_at <= func.now())
            .label("due"),
        )
        .where(Card.deck_id == page.c.id)
        .correlate(page)
        .lateral()
    )
    statement = (
        select(
            page.c.id,
            page.c.name,
            page.c.visibility,
            counts.c.cards,
            counts.c.new,
            counts.c.due,
            page.c.total,
        )
        .select_from(page.join(counts, true()))
        .order_by(page.c.created_at.desc(), page.c.id.desc())
    )
    rows = (await session.execute(statement)).all()
    if not rows:
        # An offset beyond the last deck leaves no row carrying the window count.
        total = (
            await session.scalar(
                select(func.count()).select_from(Deck).where(Deck.user_id == user_id)
            )
            if offset
            else 0
        )
        return [], total or 0

    items = [
        DeckListItem(
            id=deck_id,
            name=name,
            visibility=visibility,
            card_counts=CardCounts(total=cards, new=new, due=due),
        )
        for deck_id, name, visibility, cards, new, due, _ in rows
    ]
    return items, rows[0].total


async def _flush(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        state, constraint = constraint_details(exc)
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
    if data.visibility is not None:
        deck.visibility = data.visibility
    await _flush(session)
    return deck


async def delete_owned(session: AsyncSession, user_id: UUID, deck_id: UUID) -> bool:
    statement = delete(Deck).where(Deck.id == deck_id, Deck.user_id == user_id).returning(Deck.id)
    return await session.scalar(statement) is not None


async def get_shared(session: AsyncSession, deck_id: UUID) -> SharedDeckResult | None:
    statement = select(Deck.id, Deck.name).where(
        Deck.id == deck_id, Deck.visibility == DeckVisibility.BY_LINK
    )
    row = (await session.execute(statement)).one_or_none()
    return SharedDeckResult(id=row.id, name=row.name) if row is not None else None


async def lock_shared_source(session: AsyncSession, deck_id: UUID) -> Deck | None:
    # Serialize cloning with changes to the source deck's visibility.
    statement = (
        select(Deck)
        .where(Deck.id == deck_id, Deck.visibility == DeckVisibility.BY_LINK)
        .with_for_update(read=True)
    )
    return await session.scalar(statement)
