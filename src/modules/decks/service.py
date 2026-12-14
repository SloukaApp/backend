from datetime import datetime
from uuid import UUID

from src.core.schemas import Page
from src.core.telemetry import stage
from src.core.uow import UnitOfWork
from src.modules.decks import card_repository, repository
from src.modules.decks.dto import (
    CardListItem,
    CardNoteResult,
    CardProgress,
    CardResult,
    CreateCardInput,
    CreateDeckInput,
    DeckListResult,
    DeckResult,
    ExampleResult,
    MeaningResult,
    ReviewCardContent,
    SharedCardItemResult,
    SharedCardResult,
    SharedDeckResult,
    UpdateDeckInput,
    UpdateExampleInput,
    UpdateMeaningInput,
    UpdateNoteInput,
)
from src.modules.decks.errors import CardContentNotFoundError, DeckNotFoundError
from src.modules.decks.models import Deck


class DecksService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def list_decks(self, user_id: UUID, limit: int, offset: int) -> DeckListResult:
        """List the caller's decks with card counts."""
        with stage("decks.list_decks"):
            items, total = await repository.list_owned(self.uow.session, user_id, limit, offset)
            return DeckListResult(items=items, total=total, limit=limit, offset=offset)

    async def create_deck(self, user_id: UUID, data: CreateDeckInput) -> DeckResult:
        """Create a private deck.

        Raises DeckNameConflictError, DeckOwnerNotFoundError, or InvalidDeckNameError.
        """
        with stage("decks.create_deck"):
            deck = await repository.insert(self.uow.session, user_id, data.name)
            return self._deck_result(deck)

    async def update_deck(self, user_id: UUID, deck_id: UUID, data: UpdateDeckInput) -> DeckResult:
        """Update the supplied fields on an owned deck.

        Raises DeckNotFoundError, DeckNameConflictError, or InvalidDeckNameError.
        """
        with stage("decks.update_deck"):
            deck = await repository.update_owned(self.uow.session, user_id, deck_id, data)
            if deck is None:
                raise DeckNotFoundError
            return self._deck_result(deck)

    async def get_shared_deck(self, deck_id: UUID) -> SharedDeckResult:
        """Read the link preview. Raises DeckNotFoundError when sharing is closed."""
        with stage("decks.get_shared_deck"):
            deck = await repository.get_shared(self.uow.session, deck_id)
            if deck is None:
                raise DeckNotFoundError
            return deck

    async def list_shared_cards(
        self, deck_id: UUID, limit: int, offset: int
    ) -> Page[SharedCardItemResult]:
        """Read a page of shared words. Raises DeckNotFoundError."""
        with stage("decks.list_shared_cards"):
            page = await card_repository.list_shared(self.uow.session, deck_id, limit, offset)
            if page is None:
                raise DeckNotFoundError
            return page

    async def get_shared_card(self, deck_id: UUID, card_id: UUID) -> SharedCardResult:
        """Read learning content. Raises DeckNotFoundError or CardContentNotFoundError."""
        with stage("decks.get_shared_card"):
            card = await card_repository.get_shared_content(self.uow.session, deck_id, card_id)
            if card is None:
                raise CardContentNotFoundError
            with stage("decks.card_result"):
                return SharedCardResult.model_validate(card, from_attributes=True)

    async def clone_shared_deck(
        self, user_id: UUID, deck_id: UUID, data: CreateDeckInput
    ) -> DeckResult:
        """Clone a shared deck with the requested name.

        Raises DeckNotFoundError, DeckNameConflictError, DeckOwnerNotFoundError,
        or InvalidDeckNameError.
        """
        with stage("decks.clone_shared_deck"):
            with stage("decks.lock_shared_source"):
                source = await repository.lock_shared_source(self.uow.session, deck_id)
            if source is None:
                raise DeckNotFoundError
            with stage("decks.create_deck"):
                target = await repository.insert(self.uow.session, user_id, data.name)
            with stage("decks.copy_content"):
                await card_repository.copy_content(self.uow.session, source.id, target.id)
            return self._deck_result(target)

    async def delete_deck(self, user_id: UUID, deck_id: UUID) -> None:
        """Remove an owned deck and its cards. Raises DeckNotFoundError."""
        with stage("decks.delete_deck"):
            if not await repository.delete_owned(self.uow.session, user_id, deck_id):
                raise DeckNotFoundError

    @staticmethod
    def _deck_result(deck: Deck) -> DeckResult:
        return DeckResult(id=deck.id, name=deck.name, visibility=deck.visibility)

    async def create_card(self, user_id: UUID, deck_id: UUID, data: CreateCardInput) -> CardResult:
        """Create a new card with all its content.

        Raises DeckNotFoundError, CardWordConflictError, or InvalidCardContentError.
        """
        with stage("decks.create_card"):
            card = await card_repository.insert_owned(self.uow.session, user_id, deck_id, data)
            if card is None:
                raise DeckNotFoundError
            with stage("decks.card_result"):
                return CardResult.model_validate(card, from_attributes=True)

    async def list_cards(
        self, user_id: UUID, deck_id: UUID, limit: int, offset: int
    ) -> Page[CardListItem]:
        """List cards in an owned deck. Raises DeckNotFoundError."""
        with stage("decks.list_cards"):
            page = await card_repository.list_owned(
                self.uow.session, user_id, deck_id, limit, offset
            )
            if page is None:
                raise DeckNotFoundError
            items, total = page
            return Page[CardListItem](items=items, total=total, limit=limit, offset=offset)

    async def get_card(self, user_id: UUID, deck_id: UUID, card_id: UUID) -> CardResult:
        """Read the owned card and its content. Raises CardContentNotFoundError."""
        with stage("decks.get_card"):
            card = await card_repository.get_owned(self.uow.session, user_id, deck_id, card_id)
            if card is None:
                raise CardContentNotFoundError
            with stage("decks.card_result"):
                return CardResult.model_validate(card, from_attributes=True)

    async def update_meaning(
        self,
        user_id: UUID,
        deck_id: UUID,
        card_id: UUID,
        meaning_id: UUID,
        data: UpdateMeaningInput,
    ) -> MeaningResult:
        """Change one definition. Raises CardContentNotFoundError or InvalidCardContentError."""
        with stage("decks.update_meaning"):
            meaning = await card_repository.update_meaning(
                self.uow.session, user_id, deck_id, card_id, meaning_id, data.definition
            )
            if meaning is None:
                raise CardContentNotFoundError
            return MeaningResult.model_validate(meaning, from_attributes=True)

    async def update_example(
        self,
        user_id: UUID,
        deck_id: UUID,
        card_id: UUID,
        meaning_id: UUID,
        example_id: UUID,
        data: UpdateExampleInput,
    ) -> ExampleResult:
        """Change one example. Raises CardContentNotFoundError or InvalidCardContentError."""
        with stage("decks.update_example"):
            example = await card_repository.update_example(
                self.uow.session, user_id, deck_id, card_id, meaning_id, example_id, data.text
            )
            if example is None:
                raise CardContentNotFoundError
            return ExampleResult.model_validate(example, from_attributes=True)

    async def delete_example(
        self,
        user_id: UUID,
        deck_id: UUID,
        card_id: UUID,
        meaning_id: UUID,
        example_id: UUID,
    ) -> None:
        """Delete one example. Raises CardContentNotFoundError."""
        with stage("decks.delete_example"):
            if not await card_repository.delete_example(
                self.uow.session, user_id, deck_id, card_id, meaning_id, example_id
            ):
                raise CardContentNotFoundError

    async def update_note(
        self, user_id: UUID, deck_id: UUID, card_id: UUID, data: UpdateNoteInput
    ) -> CardNoteResult:
        """Replace or clear a private note. Raises CardContentNotFoundError."""
        with stage("decks.update_note"):
            card = await card_repository.update_note(
                self.uow.session, user_id, deck_id, card_id, data.note
            )
            if card is None:
                raise CardContentNotFoundError
            return CardNoteResult(note=card.note)

    async def delete_card(self, user_id: UUID, deck_id: UUID, card_id: UUID) -> None:
        """Remove a card and its owned content. Raises CardContentNotFoundError."""
        with stage("decks.delete_card"):
            if not await card_repository.delete_owned(self.uow.session, user_id, deck_id, card_id):
                raise CardContentNotFoundError

    async def select_review_cards(
        self, user_id: UUID, deck_id: UUID, at: datetime, limit: int, new_limit: int
    ) -> list[UUID]:
        """Select ordered owned card IDs. Raises DeckNotFoundError."""
        return await card_repository.select_review_cards(
            self.uow.session, user_id, deck_id, at, limit, new_limit
        )

    async def lock_card_progress(self, user_id: UUID, deck_id: UUID, card_id: UUID) -> CardProgress:
        """Lock and materialize current progress. Raises CardContentNotFoundError."""
        card = await card_repository.lock_progress(self.uow.session, user_id, deck_id, card_id)
        return CardProgress.model_validate(card, from_attributes=True)

    async def apply_card_progress(
        self, user_id: UUID, deck_id: UUID, card_id: UUID, progress: CardProgress
    ) -> None:
        """Apply progress in the caller's transaction. Raises CardContentNotFoundError."""
        await card_repository.apply_progress(self.uow.session, user_id, deck_id, card_id, progress)

    async def review_content(
        self, user_id: UUID, deck_id: UUID, card_ids: list[UUID]
    ) -> dict[UUID, ReviewCardContent]:
        """Read words and ordered definitions for the caller's available cards."""
        return await card_repository.review_content(self.uow.session, user_id, deck_id, card_ids)
