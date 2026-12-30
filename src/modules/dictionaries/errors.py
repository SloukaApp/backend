from src.core.errors import ApplicationError


class InvalidReleaseError(ApplicationError):
    """Unknown release, inconsistent dictionary facts or an invalid state transition."""
