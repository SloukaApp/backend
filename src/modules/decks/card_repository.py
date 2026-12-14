from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, and_, func, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, load_only, selectinload

from src.core.db import constraint_details
from src.core.schemas import Page
from src.core.telemetry import stage
from src.modules.decks.domain import DeckVisibility
from src.modules.decks.dto import (
    CardListItem,
    CardProgress,
    CreateCardInput,
    ReviewCardContent,
    SharedCardItemResult,
)
from src.modules.decks.errors import (
    CardContentNotFoundError,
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
    with stage("decks.check_ownership"):
        owned_deck = await session.scalar(
            select(Deck.id)
            .where(Deck.id == deck_id, Deck.user_id == user_id)
            .with_for_update(read=True, key_share=True)
        )
    if owned_deck is None:
        return None

    with stage("decks.save_card"):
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
    with stage("decks.load_card"):
        result = await session.execute(statement)
    return result.unique().scalar_one_or_none()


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


async def select_review_cards(
    session: AsyncSession, user_id: UUID, deck_id: UUID, at: datetime, limit: int, new_limit: int
) -> list[UUID]:
    deck = await session.scalar(
        select(Deck.id)
        .where(Deck.user_id == user_id, Deck.id == deck_id)
        .with_for_update(read=True, key_share=True)
    )
    if deck is None:
        raise DeckNotFoundError
    owned = select(Card.id).where(Card.deck_id == deck_id).with_for_update(read=True)
    due = list(
        await session.scalars(
            owned.where(Card.next_review_at <= at)
            .order_by(Card.next_review_at, Card.id)
            .limit(limit)
        )
    )
    remaining = min(new_limit, limit - len(due))
    if remaining:
        due.extend(
            await session.scalars(
                owned.where(Card.is_new).order_by(Card.created_at, Card.id).limit(remaining)
            )
        )
    return due


async def lock_progress(session: AsyncSession, user_id: UUID, deck_id: UUID, card_id: UUID) -> Card:
    card = await session.scalar(_owned_card(user_id, deck_id, card_id).with_for_update(of=Card))
    if card is None:
        raise CardContentNotFoundError
    return card


async def apply_progress(
    session: AsyncSession, user_id: UUID, deck_id: UUID, card_id: UUID, progress: CardProgress
) -> None:
    statement = (
        update(Card)
        .where(
            Card.id == card_id,
            Card.deck_id == deck_id,
            Deck.id == Card.deck_id,
            Deck.user_id == user_id,
        )
        .values(**progress.model_dump())
        .returning(Card.id)
    )
    if await session.scalar(statement) is None:
        raise CardContentNotFoundError


async def review_content(
    session: AsyncSession, user_id: UUID, deck_id: UUID, card_ids: list[UUID]
) -> dict[UUID, ReviewCardContent]:
    rows = await session.execute(
        select(Card.id, Card.word, CardMeaning.definition)
        .join(Deck, Deck.id == Card.deck_id)
        .outerjoin(CardMeaning, CardMeaning.card_id == Card.id)
        .where(Deck.user_id == user_id, Deck.id == deck_id, Card.id.in_(card_ids))
        .order_by(Card.id, CardMeaning.position)
    )
    content: dict[UUID, ReviewCardContent] = {}
    for card_id, word, definition in rows:
        if card_id not in content:
            content[card_id] = ReviewCardContent(word=word, definitions=[])
        if definition is not None:
            content[card_id].definitions.append(definition)
    return content


async def list_shared(
    session: AsyncSession, deck_id: UUID, limit: int, offset: int
) -> Page[SharedCardItemResult] | None:
    total = select(func.count()).where(Card.deck_id == Deck.id).correlate(Deck).scalar_subquery()
    page = (
        select(Card.id, Card.word, Card.created_at)
        .where(Card.deck_id == Deck.id)
        .order_by(Card.created_at.desc(), Card.id.desc())
        .limit(limit)
        .offset(offset)
        .correlate(Deck)
        .lateral()
    )
    statement = (
        select(page.c.id, page.c.word, total.label("total"))
        .select_from(Deck)
        .outerjoin(page, true())
        .where(Deck.id == deck_id, Deck.visibility == DeckVisibility.BY_LINK)
        .order_by(page.c.created_at.desc(), page.c.id.desc())
    )
    rows = (await session.execute(statement)).all()
    if not rows:
        return None
    return Page[SharedCardItemResult](
        items=[
            SharedCardItemResult(id=row.id, word=row.word) for row in rows if row.id is not None
        ],
        total=rows[0].total,
        limit=limit,
        offset=offset,
    )


_CONTENT_OPTIONS = (
    load_only(Card.id, Card.word),
    joinedload(Card.meanings).joinedload(CardMeaning.examples),
)


async def get_shared_content(session: AsyncSession, deck_id: UUID, card_id: UUID) -> Card | None:
    statement = (
        select(Deck.id, Card)
        .select_from(Deck)
        .outerjoin(Card, and_(Card.deck_id == Deck.id, Card.id == card_id))
        .where(Deck.id == deck_id, Deck.visibility == DeckVisibility.BY_LINK)
        .options(*_CONTENT_OPTIONS)
    )
    row = (await session.execute(statement)).unique().one_or_none()
    if row is None:
        raise DeckNotFoundError
    _, card = row
    return card


async def copy_content(session: AsyncSession, source_id: UUID, target_id: UUID) -> None:
    # Read all three tables in one PostgreSQL statement snapshot.
    statement = (
        select(Card)
        .where(Card.deck_id == source_id)
        .options(*_CONTENT_OPTIONS)
        .order_by(Card.created_at, Card.id)
    )
    for card in (await session.scalars(statement)).unique():
        session.add(
            Card(
                deck_id=target_id,
                word=card.word,
                meanings=[
                    CardMeaning(
                        position=meaning.position,
                        definition=meaning.definition,
                        dictionary_name=meaning.dictionary_name,
                        examples=[
                            MeaningExample(position=example.position, text=example.text)
                            for example in meaning.examples
                        ],
                    )
                    for meaning in card.meanings
                ],
            )
        )
    await _flush_content(session)
