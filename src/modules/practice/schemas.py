from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from src.modules.practice.domain import FinishReason, PracticeMode, ReviewGrade


class StartSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deck_id: UUID
    mode: PracticeMode


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_card_id: UUID
    event_id: UUID
    grade: ReviewGrade

    @field_validator("grade", mode="before")
    @classmethod
    def require_integer(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("Expected integer grade")
        return value


class CardContentResponse(BaseModel):
    word: str
    definitions: list[str]


class SessionItemResponse(BaseModel):
    content: CardContentResponse | None = None
    id: UUID
    original_card_id: UUID
    card_id: UUID | None
    position: int
    grade: ReviewGrade | None


class SessionResponse(BaseModel):
    id: UUID
    deck_id: UUID | None
    mode: PracticeMode
    started_at: datetime
    finished_at: datetime | None
    finish_reason: FinishReason | None
    cards: list[SessionItemResponse]
    answered: int
    successful: int


class ReviewResponse(BaseModel):
    ef: Decimal
    interval: int
    repetitions: int
    is_new: bool
    next_review_at: datetime | None
    learned_at: datetime | None
    event_id: UUID
    session_card_id: UUID
    accepted_at: datetime
    grade: ReviewGrade
