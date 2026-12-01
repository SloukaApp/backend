from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.decks.dto import CardProgress
from src.modules.practice.domain import FinishReason, PracticeMode
from src.modules.practice.dto import AnswerInput, ReviewResult, SessionItem
from src.modules.practice.errors import PracticeNotFoundError
from src.modules.practice.models import PracticeSession, Review, SessionCard


async def create_session(
    db: AsyncSession,
    user_id: UUID,
    deck_id: UUID,
    mode: PracticeMode,
    at: datetime,
    cards: list[UUID],
) -> tuple[PracticeSession, list[SessionItem]]:
    session = PracticeSession(user_id=user_id, deck_id=deck_id, mode=mode, started_at=at)
    db.add(session)
    await db.flush()
    issued = [
        SessionCard(session_id=session.id, card_id=card, original_card_id=card, position=index)
        for index, card in enumerate(cards, start=1)
    ]
    db.add_all(issued)
    await db.flush()
    items = [
        SessionItem(
            id=item.id,
            card_id=item.card_id,
            original_card_id=item.original_card_id,
            position=item.position,
            grade=None,
        )
        for item in issued
    ]
    return session, items


async def owned_session(
    db: AsyncSession, user_id: UUID, session_id: UUID, *, write: bool
) -> PracticeSession:
    query = select(PracticeSession).where(
        PracticeSession.user_id == user_id, PracticeSession.id == session_id
    )
    session = await db.scalar(query.with_for_update(read=not write))
    if session is None:
        raise PracticeNotFoundError
    return session


async def session_items(db: AsyncSession, session_id: UUID) -> list[SessionItem]:
    rows = await db.execute(
        select(
            SessionCard.id,
            SessionCard.original_card_id,
            SessionCard.card_id,
            SessionCard.position,
            Review.grade,
        )
        .outerjoin(Review)
        .where(SessionCard.session_id == session_id)
        .order_by(SessionCard.position)
    )
    return [SessionItem.model_validate(row) for row in rows.mappings()]


async def prior_event(
    db: AsyncSession, user_id: UUID, event_id: UUID
) -> tuple[Review, UUID] | None:
    # Serialize identical event keys even when submitted for different sessions.
    await db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"{user_id}/{event_id}", 0)))
    )
    row = (
        await db.execute(
            select(Review, SessionCard.session_id)
            .join(SessionCard)
            .where(Review.user_id == user_id, Review.event_id == event_id)
        )
    ).one_or_none()
    return None if row is None else (row[0], row[1])


@dataclass(frozen=True, slots=True, kw_only=True)
class AnswerTarget:
    card_id: UUID
    already_answered: bool
    last_pending: bool


async def answer_target(db: AsyncSession, session_id: UUID, item_id: UUID) -> AnswerTarget:
    # The caller holds the session lock, so its answer set is stable until commit.
    other_pending = (
        select(SessionCard.id)
        .outerjoin(Review)
        .where(
            SessionCard.session_id == session_id,
            SessionCard.id != item_id,
            SessionCard.card_id.is_not(None),
            Review.id.is_(None),
        )
        .correlate(None)
        .exists()
    )
    row = (
        await db.execute(
            select(SessionCard.card_id, Review.id.is_not(None), other_pending)
            .outerjoin(Review)
            .where(SessionCard.session_id == session_id, SessionCard.id == item_id)
        )
    ).one_or_none()
    if row is None:
        raise PracticeNotFoundError
    card_id, already_answered, has_other_pending = row
    if card_id is None:
        raise PracticeNotFoundError
    return AnswerTarget(
        card_id=card_id, already_answered=already_answered, last_pending=not has_other_pending
    )


async def save_review(
    db: AsyncSession, user_id: UUID, data: AnswerInput, at: datetime, progress: CardProgress
) -> ReviewResult:
    review = (
        await db.scalars(
            insert(Review)
            .values(user_id=user_id, accepted_at=at, **data.model_dump(), **progress.model_dump())
            .returning(Review)
        )
    ).one()
    return ReviewResult.model_validate(review, from_attributes=True)


async def finish(
    db: AsyncSession, session: PracticeSession, reason: FinishReason, at: datetime
) -> None:
    if session.finished_at is None:
        session.finished_at = at
        session.finish_reason = reason
        await db.flush()
