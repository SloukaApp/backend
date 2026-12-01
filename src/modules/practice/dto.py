from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from src.modules.decks.dto import CardProgress, ReviewCardContent
from src.modules.practice.domain import FinishReason, PracticeMode, ReviewGrade


class AnswerInput(BaseModel):
    session_card_id: UUID
    event_id: UUID
    grade: ReviewGrade


class ReviewResult(CardProgress):
    event_id: UUID
    session_card_id: UUID
    accepted_at: datetime
    grade: ReviewGrade


class SessionItem(BaseModel):
    content: ReviewCardContent | None = None
    id: UUID
    original_card_id: UUID
    card_id: UUID | None
    position: int
    grade: ReviewGrade | None


class SessionResult(BaseModel):
    id: UUID
    deck_id: UUID | None
    mode: PracticeMode
    started_at: datetime
    finished_at: datetime | None
    finish_reason: FinishReason | None
    cards: list[SessionItem]
    answered: int
    successful: int
