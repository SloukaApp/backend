from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import IntEnum, StrEnum

MAX_INTERVAL_DAYS = 365


class ReviewGrade(IntEnum):
    AGAIN = 1
    HARD = 2
    GOOD = 4
    EASY = 5

    @property
    def is_successful(self) -> bool:
        return self in (ReviewGrade.GOOD, ReviewGrade.EASY)


class PracticeMode(StrEnum):
    FORWARD = "forward"
    REVERSE = "reverse"


class FinishReason(StrEnum):
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    DECK_DELETED = "deck_deleted"


@dataclass(frozen=True, slots=True)
class LearningState:
    ef: Decimal
    interval: int
    repetitions: int
    is_new: bool
    next_review_at: datetime | None
    learned_at: datetime | None


def calculate_sm2(previous: LearningState, grade: int, accepted_at: datetime) -> LearningState:
    """Calculate the next state from an accepted review in UTC.

    Raises ValueError if the grade is outside the review scale.
    """
    review_grade = ReviewGrade(grade)
    success = review_grade.is_successful
    repetitions = previous.repetitions + 1 if success else 0

    interval = 1
    if repetitions == 2:
        interval = 6
    elif repetitions >= 3:
        days = previous.interval * previous.ef
        interval = min(MAX_INTERVAL_DAYS, int(days.to_integral_value(rounding=ROUND_HALF_UP)))

    distance_from_easy = ReviewGrade.EASY - review_grade
    penalty = distance_from_easy * (Decimal("0.08") + distance_from_easy * Decimal("0.02"))
    ef = previous.ef + Decimal("0.1") - penalty
    learned_at = previous.learned_at
    if success and learned_at is None:
        learned_at = accepted_at

    return LearningState(
        ef=max(Decimal("1.3"), ef),
        interval=interval,
        repetitions=repetitions,
        is_new=False,
        next_review_at=accepted_at + timedelta(days=interval),
        learned_at=learned_at,
    )
