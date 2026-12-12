from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid7

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db import BaseModel
from src.modules.practice.domain import FinishReason, PracticeMode


class PracticeSession(BaseModel):
    __tablename__ = "practice_sessions"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    deck_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("decks.id", ondelete="SET NULL"), index=True
    )
    mode: Mapped[PracticeMode] = mapped_column(
        Enum(
            PracticeMode,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda members: [m.value for m in members],
            name="mode",
        )
    )
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    finish_reason: Mapped[FinishReason | None] = mapped_column(
        Enum(
            FinishReason,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda members: [m.value for m in members],
            name="finish_reason",
        )
    )
    __table_args__ = (
        CheckConstraint("(finished_at IS NULL) = (finish_reason IS NULL)", name="finish_state"),
    )


class SessionCard(BaseModel):
    __tablename__ = "practice_session_cards"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    session_id: Mapped[UUID] = mapped_column(ForeignKey("practice_sessions.id", ondelete="CASCADE"))
    card_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("cards.id", ondelete="SET NULL"), index=True
    )
    original_card_id: Mapped[UUID]
    position: Mapped[int]
    __table_args__ = (
        UniqueConstraint("session_id", "position", name="uq_session_card_position"),
        UniqueConstraint("session_id", "original_card_id", name="uq_session_card_original"),
        CheckConstraint("card_id = original_card_id", name="card_identity"),
    )


class Review(BaseModel):
    __tablename__ = "practice_reviews"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    event_id: Mapped[UUID]
    session_card_id: Mapped[UUID] = mapped_column(
        ForeignKey("practice_session_cards.id", ondelete="CASCADE"), unique=True
    )
    grade: Mapped[int]
    accepted_at: Mapped[datetime]
    ef: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    interval: Mapped[int]
    repetitions: Mapped[int]
    is_new: Mapped[bool]
    learned_at: Mapped[datetime | None]
    next_review_at: Mapped[datetime]
    __table_args__ = (
        Index("ix_practice_reviews_user_id_accepted_at", "user_id", "accepted_at"),
        UniqueConstraint("user_id", "event_id"),
        CheckConstraint("grade IN (1,2,4,5)", name="grade"),
    )
