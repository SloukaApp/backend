from uuid import UUID

from src.core.uow import UnitOfWork
from src.modules.decks import repository
from src.modules.decks.dto import CreateDeckInput, DeckListResult, DeckResult, UpdateDeckInput
from src.modules.decks.errors import DeckNotFoundError
from src.modules.decks.models import Deck


class DecksService:
    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def list_decks(self, user_id: UUID, limit: int, offset: int) -> DeckListResult:
        """List the caller's decks with card counts."""
        items, total = await repository.list_owned(self.uow.session, user_id, limit, offset)
        return DeckListResult(items=items, total=total, limit=limit, offset=offset)

    async def create_deck(self, user_id: UUID, data: CreateDeckInput) -> DeckResult:
        """Create a private deck.

        Raises DeckNameConflictError, DeckOwnerNotFoundError, or InvalidDeckNameError.
        """
        deck = await repository.insert(self.uow.session, user_id, data.name)
        return self._deck_result(deck)

    async def update_deck(self, user_id: UUID, deck_id: UUID, data: UpdateDeckInput) -> DeckResult:
        """Update the supplied fields on an owned deck.

        Raises DeckNotFoundError, DeckNameConflictError, or InvalidDeckNameError.
        """
        deck = await repository.update_owned(self.uow.session, user_id, deck_id, data)
        if deck is None:
            raise DeckNotFoundError
        return self._deck_result(deck)

    @staticmethod
    def _deck_result(deck: Deck) -> DeckResult:
        return DeckResult(id=deck.id, name=deck.name, visibility=deck.visibility)
