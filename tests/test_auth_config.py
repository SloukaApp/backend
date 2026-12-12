from os import environ
from secrets import token_urlsafe

import pytest
from pydantic import ValidationError

from src.core.config import AuthConfig, Settings, WorkerSettings


def assert_secret_hidden(error: ValidationError, secret: str) -> None:
    # Pydantic can truncate a value in the middle while exposing both ends.
    assert secret[:8] not in str(error)
    assert secret[-8:] not in str(error)


@pytest.mark.parametrize("field", ["jwt_secret", "confirmation_secret"])
def test_short_secret_is_rejected_without_disclosure(field: str) -> None:
    secrets = {"jwt_secret": token_urlsafe(32), "confirmation_secret": token_urlsafe(32)}
    secrets[field] = secrets[field][:31]
    with pytest.raises(ValidationError) as error:
        AuthConfig.model_validate(secrets)
    assert [item["loc"] for item in error.value.errors()] == [(field,)]
    assert_secret_hidden(error.value, secrets[field])


@pytest.mark.parametrize("settings", [Settings, WorkerSettings])
def test_process_settings_require_distinct_secrets(
    settings: type[Settings] | type[WorkerSettings], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Extra auth settings can push both secrets outside Pydantic's truncated error preview.
    for key in list(environ):
        if key.upper().startswith("AUTH__"):
            monkeypatch.delenv(key)
    secret = token_urlsafe(32)[:32]
    monkeypatch.setenv("DB__DSN", "postgresql+asyncpg://localhost/test")
    monkeypatch.setenv("REDIS__DSN", "redis://localhost")
    monkeypatch.setenv("SMTP__HOST", "localhost")
    monkeypatch.setenv("SMTP__FROM_EMAIL", "test@example.org")
    monkeypatch.setenv("AUTH__JWT_SECRET", secret)
    monkeypatch.setenv("AUTH__CONFIRMATION_SECRET", secret)
    with pytest.raises(ValidationError) as error:
        settings(_env_file=None)
    assert_secret_hidden(error.value, secret)

    monkeypatch.setenv("AUTH__CONFIRMATION_SECRET", token_urlsafe(32)[:32])
    assert len(settings(_env_file=None).auth.jwt_secret) == 32
