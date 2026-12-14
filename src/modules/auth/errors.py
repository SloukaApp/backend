from enum import StrEnum

from src.core.errors import ApplicationError


class TokenRejection(StrEnum):
    MISSING = "missing_token"
    INVALID = "invalid_token"
    EXPIRED = "expired_token"
    REVOKED = "revoked_token"
    ACCOUNT_MISSING = "account_missing"
    DEVICE_MISSING = "device_missing"


class _InvalidTokenError(ApplicationError):
    def __init__(self, *args: object, reason: TokenRejection = TokenRejection.INVALID) -> None:
        super().__init__(*args)
        self.reason = reason


class InvalidAccessError(_InvalidTokenError):
    pass


class InvalidRefreshError(_InvalidTokenError):
    pass


def token_rejection(exc: Exception) -> str | None:
    return exc.reason.value if isinstance(exc, _InvalidTokenError) else None


class InvalidConfirmationError(ApplicationError):
    pass


class InvalidPasswordResetError(ApplicationError):
    pass


class EmailUnconfirmedError(ApplicationError):
    pass


class DeviceLimitError(ApplicationError):
    pass


class DeviceNotFoundError(ApplicationError):
    pass


class ConfirmationConflictError(ApplicationError):
    pass


class ConfirmationEnqueueError(ApplicationError):
    pass


class PasswordResetEnqueueError(ApplicationError):
    pass


class AuthorizationConflictError(ApplicationError):
    pass
