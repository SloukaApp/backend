from uuid import UUID

from sqlalchemy import Select, func, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from src.core.db import constraint_details
from src.modules.decks.dto import CardListItem, CreateCardInput
from src.modules.decks.errors import (
    CardWordConflictError,
    DeckNotFoundError,
    InvalidCardContentError,
)
from src.modules.decks.models import CARD_WORD_INDEX, Card, CardMeaning, Deck, MeaningExample


async def _flush_content(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        state, constraint = constraint_details(exc)
        if state == "23505" and constraint == CARD_WORD_INDEX:
            raise CardWordConflictError from exc
        if state == "23503" and constraint == "fk_cards_deck_id_decks":
            raise DeckNotFoundError from exc
        if state == "23514" and constraint in {
            "ck_cards_word_nonempty",
            "ck_card_meanings_definition_nonempty",
            "ck_meaning_examples_text_nonempty",
        }:
            raise InvalidCardContentError from exc
        raise


async def insert_owned(
    session: AsyncSession, user_id: UUID, deck_id: UUID, data: CreateCardInput
) -> Card | None:
    owned_deck = await session.scalar(
        select(Deck.id)
        .where(Deck.id == deck_id, Deck.user_id == user_id)
        .with_for_update(read=True, key_share=True)
    )
    if owned_deck is None:
        return None

    card = Card(
        deck_id=owned_deck,
        word=data.word,
        meanings=[
            CardMeaning(
                position=position,
                definition=meaning.definition,
                dictionary_name=meaning.dictionary_name,
                examples=[
                    MeaningExample(position=example_position, text=example)
                    for example_position, example in enumerate(meaning.examples)
                ],
            )
            for position, meaning in enumerate(data.meanings)
        ],
    )
    session.add(card)
    await _flush_content(session)
    return card


async def list_owned(
    session: AsyncSession, user_id: UUID, deck_id: UUID, limit: int, offset: int
) -> tuple[list[CardListItem], int] | None:
    total = select(func.count()).where(Card.deck_id == Deck.id).correlate(Deck).scalar_subquery()
    page = (
        select(
            Card.id,
            Card.deck_id,
            Card.word,
            Card.ef,
            Card.interval,
            Card.repetitions,
            Card.is_new,
            Card.next_review_at,
            Card.learned_at,
            Card.created_at,
        )
        .where(Card.deck_id == Deck.id)
        .order_by(Card.created_at.desc(), Card.id.desc())
        .limit(limit)
        .offset(offset)
        .correlate(Deck)
        .lateral()
    )
    # The deck row distinguishes an empty page from a missing or inaccessible deck.
    statement = (
        select(page, total.label("total"))
        .select_from(Deck)
        .outerjoin(page, true())
        .where(Deck.id == deck_id, Deck.user_id == user_id)
        .order_by(page.c.created_at.desc(), page.c.id.desc())
    )
    rows = (await session.execute(statement)).mappings().all()
    if not rows:
        return None
    items = [CardListItem.model_validate(row) for row in rows if row["id"] is not None]
    return items, rows[0]["total"]


def _owned_card(user_id: UUID, deck_id: UUID, card_id: UUID) -> Select[Card]:
    return (
        select(Card)
        .join(Deck, Card.deck_id == Deck.id)
        .where(Deck.user_id == user_id, Deck.id == deck_id, Card.id == card_id)
    )


async def get_owned(
    session: AsyncSession, user_id: UUID, deck_id: UUID, card_id: UUID
) -> Card | None:
    statement = _owned_card(user_id, deck_id, card_id).options(
        joinedload(Card.meanings).joinedload(CardMeaning.examples)
    )
    return (await session.execute(statement)).unique().scalar_one_or_none()


async def update_meaning(
    session: AsyncSession,
    user_id: UUID,
    deck_id: UUID,
    card_id: UUID,
    meaning_id: UUID,
    definition: str,
) -> CardMeaning | None:
    statement = (
        select(CardMeaning)
        .join(Card, CardMeaning.card_id == Card.id)
        .join(Deck, Card.deck_id == Deck.id)
        .where(
            Deck.user_id == user_id,
            Deck.id == deck_id,
            Card.id == card_id,
            CardMeaning.id == meaning_id,
        )
        .with_for_update(of=CardMeaning)
        .options(selectinload(CardMeaning.examples))
    )
    meaning = await session.scalar(statement)
    if meaning is not None:
        meaning.definition = definition
        await _flush_content(session)
    return meaning


async def _lock_owned_example(
    session: AsyncSession,
    user_id: UUID,
    deck_id: UUID,
    card_id: UUID,
    meaning_id: UUID,
    example_id: UUID,
) -> MeaningExample | None:
    statement = (
        select(MeaningExample)
        .join(CardMeaning, MeaningExample.meaning_id == CardMeaning.id)
        .join(Card, CardMeaning.card_id == Card.id)
        .join(Deck, Card.deck_id == Deck.id)
        .where(
            Deck.user_id == user_id,
            Deck.id == deck_id,
            Card.id == card_id,
            CardMeaning.id == meaning_id,
            MeaningExample.id == example_id,
        )
        .with_for_update(of=MeaningExample)
    )
    return await session.scalar(statement)


async def update_example(
    session: AsyncSession,
    user_id: UUID,
    deck_id: UUID,
    card_id: UUID,
    meaning_id: UUID,
    example_id: UUID,
    text: str,
) -> MeaningExample | None:
    example = await _lock_owned_example(session, user_id, deck_id, card_id, meaning_id, example_id)
    if example is not None:
        example.text = text
        await _flush_content(session)
    return example


async def delete_example(
    session: AsyncSession,
    user_id: UUID,
    deck_id: UUID,
    card_id: UUID,
    meaning_id: UUID,
    example_id: UUID,
) -> bool:
    example = await _lock_owned_example(session, user_id, deck_id, card_id, meaning_id, example_id)
    if example is None:
        return False
    await session.delete(example)
    await session.flush()
    return True


async def update_note(
    session: AsyncSession, user_id: UUID, deck_id: UUID, card_id: UUID, note: str | None
) -> Card | None:
    card = await session.scalar(_owned_card(user_id, deck_id, card_id).with_for_update(of=Card))
    if card is not None:
        card.note = note
        await session.flush()
    return card


async def delete_owned(session: AsyncSession, user_id: UUID, deck_id: UUID, card_id: UUID) -> bool:
    card = await session.scalar(_owned_card(user_id, deck_id, card_id).with_for_update(of=Card))
    if card is None:
        return False
    await session.delete(card)
    await session.flush()
    return True
