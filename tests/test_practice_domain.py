from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from src.modules.practice.domain import LearningState, ReviewGrade, calculate_sm2

ACCEPTED_AT = datetime(2026, 12, 1, 12, tzinfo=UTC)
NEW_CARD = LearningState(
    ef=Decimal("2.5"),
    interval=0,
    repetitions=0,
    is_new=True,
    next_review_at=None,
    learned_at=None,
)


@pytest.mark.parametrize(
    ("grade", "ef", "repetitions", "learned_at"),
    [
        (ReviewGrade.AGAIN, Decimal("1.96"), 0, None),
        (ReviewGrade.HARD, Decimal("2.18"), 0, None),
        (ReviewGrade.GOOD, Decimal("2.5"), 1, ACCEPTED_AT),
        (ReviewGrade.EASY, Decimal("2.6"), 1, ACCEPTED_AT),
    ],
)
def test_first_review_updates_new_card(
    grade: ReviewGrade, ef: Decimal, repetitions: int, learned_at: datetime | None
) -> None:
    assert calculate_sm2(NEW_CARD, grade, ACCEPTED_AT) == LearningState(
        ef=ef,
        interval=1,
        repetitions=repetitions,
        is_new=False,
        next_review_at=ACCEPTED_AT + timedelta(hours=24),
        learned_at=learned_at,
    )


def test_success_streak_resets_on_failure_without_clearing_learned_at() -> None:
    first = calculate_sm2(NEW_CARD, ReviewGrade.GOOD, ACCEPTED_AT)
    second_at = ACCEPTED_AT + timedelta(days=1)
    second = calculate_sm2(first, ReviewGrade.GOOD, second_at)
    assert (first.repetitions, first.interval) == (1, 1)
    assert (second.repetitions, second.interval) == (2, 6)
    assert second.next_review_at == second_at + timedelta(hours=144)
    assert second.learned_at == ACCEPTED_AT

    failed_at = second_at + timedelta(days=6)
    failed = calculate_sm2(second, ReviewGrade.AGAIN, failed_at)
    assert (failed.repetitions, failed.interval) == (0, 1)
    assert failed.next_review_at == failed_at + timedelta(hours=24)
    assert failed.learned_at == ACCEPTED_AT

    recovered = calculate_sm2(failed, ReviewGrade.GOOD, failed_at + timedelta(days=1))
    assert (recovered.repetitions, recovered.interval) == (1, 1)
    assert recovered.learned_at == ACCEPTED_AT


def test_first_success_after_failure_marks_card_learned() -> None:
    failed = calculate_sm2(NEW_CARD, ReviewGrade.HARD, ACCEPTED_AT)
    success_at = ACCEPTED_AT + timedelta(days=1)

    assert calculate_sm2(failed, ReviewGrade.GOOD, success_at).learned_at == success_at


@pytest.mark.parametrize(("previous_interval", "expected_interval"), [(5, 13), (10, 25)])
def test_third_success_uses_previous_ef_and_rounds_half_up(
    previous_interval: int, expected_interval: int
) -> None:
    learned_at = ACCEPTED_AT - timedelta(days=6)
    previous = LearningState(
        ef=Decimal("2.5"),
        interval=previous_interval,
        repetitions=2,
        is_new=False,
        next_review_at=ACCEPTED_AT,
        learned_at=learned_at,
    )

    assert calculate_sm2(previous, ReviewGrade.EASY, ACCEPTED_AT) == LearningState(
        ef=Decimal("2.6"),
        interval=expected_interval,
        repetitions=3,
        is_new=False,
        next_review_at=ACCEPTED_AT + timedelta(hours=expected_interval * 24),
        learned_at=learned_at,
    )


def test_long_success_streak_caps_interval_and_keeps_updating_progress() -> None:
    state = NEW_CARD
    for count in range(1, 31):
        accepted = ACCEPTED_AT + timedelta(minutes=count)
        state = calculate_sm2(state, ReviewGrade.EASY, accepted)
        assert state.repetitions == count
        assert state.next_review_at == accepted + timedelta(days=state.interval)
        if count >= 7:
            assert state.interval == 365

    assert state.ef == Decimal("5.5")
    failed = calculate_sm2(state, ReviewGrade.AGAIN, ACCEPTED_AT + timedelta(hours=1))
    assert failed.interval == 1
    assert failed.repetitions == 0
    assert failed.learned_at == state.learned_at


def test_failure_cannot_lower_ef_below_minimum() -> None:
    previous = LearningState(
        ef=Decimal("1.3"),
        interval=1,
        repetitions=0,
        is_new=False,
        next_review_at=ACCEPTED_AT,
        learned_at=None,
    )

    assert calculate_sm2(previous, ReviewGrade.AGAIN, ACCEPTED_AT).ef == Decimal("1.3")


@pytest.mark.parametrize("grade", [0, 3, 6])
def test_grades_outside_review_scale_are_rejected(grade: int) -> None:
    with pytest.raises(ValueError, match="not a valid ReviewGrade"):
        calculate_sm2(NEW_CARD, grade, ACCEPTED_AT)
