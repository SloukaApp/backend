import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid7

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from src.core.config import Settings
from src.core.uow import UnitOfWork
from src.modules.auth.adapters import decode_access
from src.modules.auth.domain import encode_access, token_hash
from src.modules.auth.models import Device, RefreshToken
from src.modules.auth.schemas import TokenResponse
from src.modules.users import repository
from src.modules.users.dto import CreateUserInput
from src.modules.users.models import User
from src.modules.users.service import UsersService


def auth_stages(spans: InMemorySpanExporter, response: httpx.Response) -> dict[str, ReadableSpan]:
    trace_id = int(response.headers["X-Request-ID"], 16)
    return {
        s.name: s
        for s in spans.get_finished_spans()
        if s.context and s.context.trace_id == trace_id and s.name.startswith("auth.")
    }


def assert_warning(span: ReadableSpan, reason: str) -> None:
    assert span.status.status_code == StatusCode.UNSET
    assert span.attributes
    assert span.attributes["logfire.level_num"] == 13
    assert span.attributes["reason"] == reason


def assert_private(
    spans: InMemorySpanExporter, reader: InMemoryMetricReader, *markers: str
) -> None:
    metrics = reader.get_metrics_data()
    assert metrics
    exported = metrics.to_json() + "".join(s.to_json() for s in spans.get_finished_spans())
    for marker in markers:
        assert marker not in exported


async def test_access_rejections(
    telemetry_client: httpx.AsyncClient,
    traced_settings: Settings,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    secret = traced_settings.auth.jwt_secret.get_secret_value()
    user_id, device_id = uuid7(), uuid7()
    now = datetime.now(UTC)
    expired = encode_access(user_id, device_id, secret, now - timedelta(hours=1))
    absent = encode_access(user_id, device_id, secret, now)
    invalid = await telemetry_client.get(
        "auth/devices", headers={"Authorization": "Basic PRIVATE_INVALID"}
    )
    assert invalid.status_code == 401
    assert_warning(auth_stages(spans, invalid)["auth.authenticate"], "invalid_token")
    for token, reason, stage in (
        (None, "missing_token", None),
        ("PRIVATE_INVALID", "invalid_token", "auth.jwt.verify"),
        (expired, "expired_token", "auth.jwt.verify"),
        (absent, "account_missing", "auth.account.load"),
    ):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = await telemetry_client.get("auth/devices", headers=headers)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        stages = auth_stages(spans, response)
        assert_warning(stages["auth.authenticate"], reason)
        if stage:
            assert_warning(stages[stage], reason)
        if stage != "auth.account.load":
            assert "auth.account.load" not in stages
    assert all(s.status.status_code != StatusCode.ERROR for s in spans.get_finished_spans())
    assert_private(
        spans,
        reader,
        secret,
        str(user_id),
        str(device_id),
        expired,
        absent,
        "PRIVATE_INVALID",
        "Signature has expired",
        "Not enough segments",
    )


async def test_account_database_failure(
    telemetry_client: httpx.AsyncClient,
    traced_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    monkeypatch.setattr(
        repository, "find_by_id", AsyncMock(side_effect=SQLAlchemyError("PRIVATE_DATABASE"))
    )
    secret = traced_settings.auth.jwt_secret.get_secret_value()
    token = encode_access(uuid7(), uuid7(), secret, datetime.now(UTC))
    response = await telemetry_client.get(
        "auth/devices", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 500
    stages = auth_stages(spans, response)
    assert stages["auth.jwt.verify"].status.status_code == StatusCode.UNSET
    for name in ("auth.account.load", "auth.authenticate"):
        assert stages[name].status.status_code == StatusCode.ERROR
        assert "reason" not in (stages[name].attributes or {})
    assert_private(spans, reader, token, "PRIVATE_DATABASE")


async def test_refresh_rotation_and_reuse(
    telemetry_app: FastAPI,
    telemetry_client: httpx.AsyncClient,
    traced_settings: Settings,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    sessions = telemetry_app.state.session_factory
    uow = UnitOfWork(sessions)
    users = UsersService(uow)
    email = f"auth-{uuid7()}@example.test"
    password = "PRIVATE_PASSWORD"
    async with uow:
        account = await users.create_user(
            CreateUserInput(email=email, password=password, consent=True, consent_version="test")
        )
        await users.confirm_email(account.id)
    try:
        denied = await telemetry_client.post(
            "auth/login", json={"email": email, "password": "PRIVATE_WRONG_PASSWORD"}
        )
        assert denied.status_code == 401
        assert_warning(auth_stages(spans, denied)["auth.login.verify"], "invalid_login")
        login = await telemetry_client.post(
            "auth/login", json={"email": email, "password": password}
        )
        assert login.status_code == 200
        pair = TokenResponse.model_validate_json(login.content)
        secret = traced_settings.auth.jwt_secret.get_secret_value()
        user_id, device_id = decode_access(pair.access_token, secret)
        body = {"refresh_token": pair.refresh_token}
        responses = await asyncio.gather(
            telemetry_client.post("auth/refresh", json=body),
            telemetry_client.post("auth/refresh", json=body),
        )
        success, rejected = sorted(responses, key=lambda r: r.status_code)
        assert (success.status_code, rejected.status_code) == (200, 401)
        rotated = TokenResponse.model_validate_json(success.content)
        assert rotated.refresh_token != pair.refresh_token
        stages = auth_stages(spans, success)
        assert set(stages) == {
            "auth.refresh",
            "auth.refresh.owner",
            "auth.refresh.account",
            "auth.refresh.validate",
            "auth.refresh.rotate",
        }
        assert all(s.status.status_code == StatusCode.UNSET for s in stages.values())
        repeated = await telemetry_client.post("auth/refresh", json=body)
        assert repeated.status_code == 401
        for response in (rejected, repeated):
            stages = auth_stages(spans, response)
            assert_warning(stages["auth.refresh"], "revoked_token")
            assert_warning(stages["auth.refresh.validate"], "revoked_token")
            assert "auth.refresh.rotate" not in stages
        assert all(s.status.status_code != StatusCode.ERROR for s in spans.get_finished_spans())
        assert_private(
            spans,
            reader,
            email,
            password,
            secret,
            str(user_id),
            str(device_id),
            pair.access_token,
            pair.refresh_token,
            token_hash(pair.refresh_token),
            rotated.access_token,
            rotated.refresh_token,
            token_hash(rotated.refresh_token),
        )
    finally:
        async with sessions.begin() as session:
            device_ids = select(Device.id).where(Device.user_id == account.id)
            await session.execute(
                delete(RefreshToken).where(RefreshToken.device_id.in_(device_ids))
            )
            await session.execute(delete(Device).where(Device.user_id == account.id))
            await session.execute(delete(User).where(User.id == account.id))
