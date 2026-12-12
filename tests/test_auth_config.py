from secrets import token_urlsafe

import pytest
from pydantic import ValidationError

from src.core.config import AuthConfig, Settings, WorkerSettings


@pytest.mark.parametrize("length", [0, 31])
def test_short_jwt_secret_is_rejected(length: int) -> None:
    with pytest.raises(ValidationError, match="jwt_secret"):
        AuthConfig.model_validate(
            {"jwt_secret": token_urlsafe(32)[:length], "confirmation_secret": token_urlsafe(32)}
        )


@pytest.mark.parametrize("settings", [Settings, WorkerSettings])
def test_process_settings_require_distinct_secrets(
    settings: type[Settings] | type[WorkerSettings], monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = token_urlsafe(32)[:32]
    monkeypatch.setenv("DB__DSN", "postgresql+asyncpg://localhost/test")
    monkeypatch.setenv("REDIS__DSN", "redis://localhost")
    monkeypatch.setenv("SMTP__HOST", "localhost")
    monkeypatch.setenv("SMTP__FROM_EMAIL", "test@example.org")
    monkeypatch.setenv("AUTH__JWT_SECRET", secret)
    monkeypatch.setenv("AUTH__CONFIRMATION_SECRET", secret)
    with pytest.raises(ValidationError, match="must be different") as error:
        settings(_env_file=None)
    assert secret not in str(error.value)

    monkeypatch.setenv("AUTH__CONFIRMATION_SECRET", token_urlsafe(32)[:32])
    assert len(settings(_env_file=None).auth.jwt_secret) == 32
