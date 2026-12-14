from datetime import UTC, datetime
from uuid import UUID

from src.core.telemetry import stage
from src.core.telemetry.metrics import note_answer_decision
from src.core.uow import UnitOfWork
from src.modules.decks.dto import CardProgress
from src.modules.decks.service import DecksService
from src.modules.practice import repository
from src.modules.practice.domain import FinishReason, LearningState, PracticeMode, calculate_sm2
from src.modules.practice.dto import AnswerInput, ReviewResult, SessionItem, SessionResult
from src.modules.practice.errors import PracticeNotFoundError, ReviewConflictError
from src.modules.practice.models import PracticeSession


class PracticeService:
    def __init__(self, uow: UnitOfWork, decks: DecksService) -> None:
        self.uow = uow
        self.decks = decks

    async def _result(self, session: PracticeSession, cards: list[SessionItem]) -> SessionResult:
        if session.deck_id is not None:
            content = await self.decks.review_content(
                session.user_id,
                session.deck_id,
                [item.card_id for item in cards if item.card_id is not None],
            )
            for item in cards:
                item.content = content.get(item.original_card_id)
        return SessionResult(
            id=session.id,
            deck_id=session.deck_id,
            mode=session.mode,
            started_at=session.started_at,
            finished_at=session.finished_at,
            finish_reason=session.finish_reason,
            cards=cards,
            answered=sum(c.grade is not None for c in cards),
            successful=sum(c.grade.is_successful for c in cards if c.grade is not None),
        )

    async def start(self, user_id: UUID, deck_id: UUID, mode: PracticeMode) -> SessionResult | None:
        """Issue an ordered review session. Raises DeckNotFoundError."""
        at = datetime.now(UTC)
        card_ids = await self.decks.select_review_cards(user_id, deck_id, at, 20, 10)
        if not card_ids:
            return None
        session, cards = await repository.create_session(
            self.uow.session, user_id, deck_id, mode, at, card_ids
        )
        return await self._result(session, cards)

    async def get(self, user_id: UUID, session_id: UUID) -> SessionResult:
        """Read an owned session. Raises PracticeNotFoundError."""
        session = await repository.owned_session(self.uow.session, user_id, session_id, write=False)
        cards = await repository.session_items(self.uow.session, session.id)
        return await self._result(session, cards)

    async def finish(self, user_id: UUID, session_id: UUID) -> SessionResult:
        """Finish an owned session. Raises PracticeNotFoundError."""
        session = await repository.owned_session(self.uow.session, user_id, session_id, write=True)
        await repository.finish(
            self.uow.session, session, FinishReason.INTERRUPTED, datetime.now(UTC)
        )
        cards = await repository.session_items(self.uow.session, session.id)
        return await self._result(session, cards)

    async def answer(self, user_id: UUID, session_id: UUID, data: AnswerInput) -> ReviewResult:
        """Accept a grade or replay its snapshot.

        Raises PracticeNotFoundError, CardContentNotFoundError or ReviewConflictError.
        """
        db = self.uow.session
        with stage("practice.check_event"):
            prior = await repository.prior_event(db, user_id, data.event_id)
        if prior is not None:
            review, original_session = prior
            if (session_id, data.session_card_id, data.grade) != (
                original_session,
                review.session_card_id,
                review.grade,
            ):
                note_answer_decision("conflict")
                raise ReviewConflictError
            result = ReviewResult.model_validate(review, from_attributes=True)
            note_answer_decision("replay")
            return result
        with stage("practice.lock_session"):
            session = await repository.owned_session(db, user_id, session_id, write=True)
        if session.deck_id is None:
            raise PracticeNotFoundError
        with stage("practice.answer_target"):
            target = await repository.answer_target(db, session_id, data.session_card_id)
        with stage("practice.lock_card"):
            progress = await self.decks.lock_card_progress(user_id, session.deck_id, target.card_id)
        if target.already_answered:
            note_answer_decision("conflict")
            raise ReviewConflictError
        at = datetime.now(UTC)
        with stage("practice.calculate_sm2"):
            state = calculate_sm2(LearningState(**progress.model_dump()), data.grade, at)
            updated = CardProgress.model_validate(state, from_attributes=True)
        with stage("practice.apply_progress"):
            await self.decks.apply_card_progress(user_id, session.deck_id, target.card_id, updated)
        with stage("practice.save_review"):
            result = await repository.save_review(db, user_id, data, at, updated)
        if target.last_pending:
            with stage("practice.finish_session"):
                await repository.finish(db, session, FinishReason.COMPLETED, at)
        note_answer_decision("accepted")
        return result
