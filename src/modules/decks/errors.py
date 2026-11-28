from src.core.errors import ApplicationError


class DeckNotFoundError(ApplicationError):
    """The requested deck does not belong to the caller or does not exist."""


class DeckOwnerNotFoundError(ApplicationError):
    """The account ceased to exist before the deck could be created."""


class DeckNameConflictError(ApplicationError):
    """Another deck owned by the caller already has this name."""


class InvalidDeckNameError(ApplicationError):
    """The deck name fails the database constraint."""


class CardContentNotFoundError(ApplicationError):
    """The card or a requested child is missing from the caller's deck."""


class CardWordConflictError(ApplicationError):
    """The caller's deck already has a card with this spelling."""


class InvalidCardContentError(ApplicationError):
    """The card content fails a database constraint."""
