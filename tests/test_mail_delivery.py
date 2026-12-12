import logging
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from runpy import run_module
from secrets import token_urlsafe
from unittest.mock import AsyncMock, Mock, create_autospec, patch
from uuid import uuid7

import aiosmtplib
import pytest

from src.core.config import SmtpConfig, WorkerSettings
from src.modules.auth.dto import PasswordResetDelivery
from src.modules.auth.service import AuthService
from src.modules.mail.adapters import SmtpDeliveryError, SmtpMailer
from src.modules.mail.dto import CodeEmail
from src.modules.mail.service import MailService


@pytest.fixture
def message() -> CodeEmail:
    now = datetime.now(UTC)
    return CodeEmail(
        message_id=uuid7(),
        email="reader@example.org",
        code="A1b2C3",
        created_at=now,
        expires_at=now + timedelta(minutes=15),
    )


@pytest.mark.parametrize(
    ("operation", "purpose"),
    [("send_confirmation", "confirm"), ("send_password_reset", "password")],
)
async def test_smtp_delivery_identifies_purpose_and_preserves_headers(
    operation: str, purpose: str, message: CodeEmail
) -> None:
    config = SmtpConfig(host="localhost", from_email="sender@example.org")
    mail = MailService(SmtpMailer(config), max_retries=2)
    can_retry = AsyncMock(return_value=True)
    first = create_autospec(aiosmtplib.SMTP, instance=True)
    second = create_autospec(aiosmtplib.SMTP, instance=True)
    first.send_message.side_effect = OSError
    with patch("src.modules.mail.adapters.aiosmtplib.SMTP", side_effect=[first, second]):
        await getattr(mail, operation)(message, can_retry=can_retry)

    can_retry.assert_awaited_once_with()
    for connection in (first, second):
        connection.close.assert_called_once_with()
        connection.send_message.assert_awaited_once()
        email = connection.send_message.await_args.args[0]
        assert email["To"] == message.email
        assert purpose in email["Subject"].lower()
        assert purpose in email.get_content().lower()
        assert message.code in email.get_content()
        assert email["Message-ID"] == f"<{message.message_id.hex}@example.org>"
        assert parsedate_to_datetime(email["Date"]) == message.created_at.replace(microsecond=0)


@pytest.mark.parametrize("expired", [True, False])
async def test_expired_or_revoked_code_stops_delivery(message: CodeEmail, expired: bool) -> None:
    sender = AsyncMock()
    sender.send.side_effect = SmtpDeliveryError
    can_retry = AsyncMock(return_value=False)
    if expired:
        message.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await MailService(sender, max_retries=2).send_confirmation(message, can_retry=can_retry)
    assert sender.send.await_count == (0 if expired else 1)
    assert can_retry.await_count == (0 if expired else 1)


async def test_worker_acknowledges_exhausted_smtp_attempts(
    message: CodeEmail, caplog: pytest.LogCaptureFixture
) -> None:
    settings = WorkerSettings(
        _env_file=None,
        db={"dsn": "postgresql+asyncpg://localhost/test"},
        redis={"dsn": "redis://localhost"},
        auth={"jwt_secret": token_urlsafe(32), "confirmation_secret": token_urlsafe(32)},
        smtp={"host": "localhost", "from_email": "sender@example.org", "max_retries": 1},
    )
    with patch("src.core.config.get_worker_settings", return_value=settings):
        worker = run_module("src.worker.bootstrap", alter_sys=True)

    delivery = PasswordResetDelivery.model_validate(message, from_attributes=True)
    sender = AsyncMock()

    async def acknowledge() -> None:
        assert sender.send.await_count == 2

    context = Mock(ack=AsyncMock(side_effect=acknowledge))
    sender.send.side_effect = SmtpDeliveryError
    context.state.dependencies.mailer = sender
    context.state.dependencies.session_factory.return_value = AsyncMock()
    with (
        patch.object(AuthService, "prepare_password_reset_delivery", return_value=delivery),
        patch.object(
            AuthService, "password_reset_delivery_is_current", return_value=True
        ) as current,
    ):
        await worker["send_password_reset"](message.message_id, None, context)

    current.assert_awaited_once_with(message.message_id)
    assert any(record.levelno == logging.WARNING for record in caplog.records)
    assert message.email not in caplog.text
    assert message.code not in caplog.text
    context.ack.assert_awaited_once_with()
