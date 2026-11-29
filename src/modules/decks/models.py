from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid7

from sqlalchemy import (
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.schema import FetchedValue

from src.core.db import BaseModel
from src.modules.decks.domain import MAX_DECK_NAME_LENGTH, DeckVisibility

DECK_NAME_INDEX = "uq_decks_user_name_lower"
CARD_WORD_INDEX = "uq_cards_deck_word_lower"


class Deck(BaseModel):
    __tablename__ = "decks"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(MAX_DECK_NAME_LENGTH))
    visibility: Mapped[DeckVisibility] = mapped_column(
        Enum(
            DeckVisibility,
            native_enum=False,
            length=10,
            values_callable=lambda members: [member.value for member in members],
            create_constraint=True,
            name="visibility",
        ),
        server_default=DeckVisibility.PRIVATE.value,
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), server_onupdate=FetchedValue()
    )

    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="name_nonempty"),
        Index("ix_decks_user_id", user_id),
        Index(DECK_NAME_INDEX, user_id, func.lower(name), unique=True),
    )


class Card(BaseModel):
    __tablename__ = "cards"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    deck_id: Mapped[UUID] = mapped_column(ForeignKey("decks.id", ondelete="CASCADE"))
    word: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    ef: Mapped[Decimal] = mapped_column(Numeric(8, 2), server_default="2.5")
    interval: Mapped[int] = mapped_column(server_default="0")
    repetitions: Mapped[int] = mapped_column(server_default="0")
    is_new: Mapped[bool] = mapped_column(server_default=true())
    next_review_at: Mapped[datetime | None]
    learned_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    meanings: Mapped[list[CardMeaning]] = relationship(
        order_by="CardMeaning.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )

    __table_args__ = (
        CheckConstraint("btrim(word) <> ''", name="word_nonempty"),
        CheckConstraint("is_new = (next_review_at IS NULL)", name="review_state"),
        Index(CARD_WORD_INDEX, deck_id, func.lower(word), unique=True),
        Index("ix_cards_deck_created_id", deck_id, created_at, id),
    )


class CardMeaning(BaseModel):
    __tablename__ = "card_meanings"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    card_id: Mapped[UUID] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    definition: Mapped[str] = mapped_column(Text)
    dictionary_name: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int]
    examples: Mapped[list[MeaningExample]] = relationship(
        order_by="MeaningExample.position",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
    )

    __table_args__ = (
        CheckConstraint("btrim(definition) <> ''", name="definition_nonempty"),
        UniqueConstraint("card_id", "position"),
    )


class MeaningExample(BaseModel):
    __tablename__ = "meaning_examples"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    meaning_id: Mapped[UUID] = mapped_column(ForeignKey("card_meanings.id", ondelete="CASCADE"))
    text: Mapped[str] = mapped_column(Text)
    position: Mapped[int]

    __table_args__ = (
        CheckConstraint("btrim(text) <> ''", name="text_nonempty"),
        UniqueConstraint("meaning_id", "position"),
    )
