from src.core.errors import ApplicationError


class PracticeNotFoundError(ApplicationError):
    """Session or issued card is unavailable."""


class ReviewConflictError(ApplicationError):
    """Event payload changed or the issued card already has an answer."""
