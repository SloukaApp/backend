from datetime import datetime
from uuid import UUID, uuid7

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, String, Text, func, true
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import FetchedValue

from src.core.db import BaseModel
from src.modules.decks.domain import MAX_DECK_NAME_LENGTH, DeckVisibility

DECK_NAME_INDEX = "uq_decks_user_name_lower"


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
    is_new: Mapped[bool] = mapped_column(server_default=true())
    next_review_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("btrim(word) <> ''", name="word_nonempty"),
        CheckConstraint("is_new = (next_review_at IS NULL)", name="review_state"),
        Index("uq_cards_deck_word_lower", deck_id, func.lower(word), unique=True),
    )
