import json
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid7

import httpx
import pytest
from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from src import main
from src.core.config import (
    AppConfig,
    CacheConfig,
    LoggingConfig,
    RedisConfig,
    Settings,
    VerbumConfig,
    get_settings,
)
from src.modules.auth.dependencies import get_current_user
from src.modules.auth.errors import InvalidAccessError
from src.modules.search.parser import PARSER_VERSION
from src.modules.search.verbum import VerbumClient
from src.modules.users.dto import UserState
from tests.verbum_support import load_article


class RedisDouble:
    def __init__(self) -> None:
        self.cached: dict[str, str] = {}
        self.writes = 0
        self.eval = AsyncMock(return_value=0)

    async def get(self, key: str) -> str | None:
        return self.cached.get(key)

    async def set(self, key: str, value: str, *, ex: int) -> None:
        assert ex == 30 * 86400
        self.writes += 1
        self.cached[key] = value


class VerbumDouble:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...], int]] = []
        self.failure: str | None = None

    def respond(self, request: httpx.Request) -> httpx.Response:
        query = request.url.params["q"]
        dictionaries = tuple(request.url.params["in"].split(","))
        page = int(request.url.params["page"])
        self.calls.append((query, dictionaries, page))
        if self.failure == "unavailable":
            return httpx.Response(503)

        assert dictionaries == ("rbs10",)
        articles = [load_article("rbs_inline_senses").model_dump()] if page < 999 else []
        if self.failure == "parse":
            articles[0]["Content"] = "<p>Missing headword</p>"
        if self.failure == "foreign":
            articles[-1]["DictionaryID"] = "foreign"
        if self.failure == "duplicate":
            dictionaries += dictionaries[:1]
        return httpx.Response(
            200,
            json={
                "DictIDs": dictionaries,
                "Q": query,
                "Prefix": "",
                "Articles": articles,
                "TermSuggestions": [f"{dictionaries[0]}:{page}"],
                "Pagination": {
                    "Current": page if page == 999 else page + 1,
                    "Total": len(dictionaries) * 10,
                    "Relation": "upstream",
                },
            },
        )


type DictionaryAPI = tuple[httpx.AsyncClient, Settings, RedisDouble, VerbumDouble, UserState]


def dictionary_settings() -> Settings:
    return Settings.model_construct(
        app=AppConfig(),
        logging=LoggingConfig(),
        redis=RedisConfig.model_validate({"dsn": "redis://localhost:6379"}),
        cache=CacheConfig(),
        verbum=VerbumConfig(
            dictionary_ids=("tsbm", "klyshka", "rbs10", "tsblm2022"), max_retries=0
        ),
    )


@asynccontextmanager
async def dictionary_api_context(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    redis: Redis | RedisDouble,
    session_factory: Callable[[], AsyncSession] | None = None,
) -> AsyncGenerator[tuple[httpx.AsyncClient, VerbumDouble, UserState]]:
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    app = main.create_app()
    account = UserState(
        id=uuid7(),
        email="reader@example.test",
        email_confirmed=True,
        onboarding_completed=False,
        timezone=None,
        reminders_enabled=False,
        reminder_time=None,
        consent_version="test",
        consent_accepted_at=datetime.now(UTC),
    )

    def current_user(request: Request) -> UserState:
        if request.headers.get("Authorization") != "Bearer test":
            raise InvalidAccessError()
        return account

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_settings] = lambda: settings
    upstream = VerbumDouble()
    app.state.redis = redis
    if session_factory is not None:
        app.state.session_factory = session_factory
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream.respond)) as verbum:
        app.state.verbum_client = VerbumClient(verbum, settings.verbum)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"Authorization": "Bearer test"},
        ) as api:
            yield api, upstream, account


@pytest.fixture
async def dictionary_api(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[DictionaryAPI]:
    redis = RedisDouble()
    settings = dictionary_settings()
    async with dictionary_api_context(monkeypatch, settings, redis) as (api, upstream, account):
        yield api, settings, redis, upstream, account


async def test_invalid_cached_result_is_replaced(dictionary_api: DictionaryAPI) -> None:
    api, _, redis, upstream, _ = dictionary_api
    path = "/api/v1/translate"
    params = {"query": "собака"}
    first = await api.get(path, params=params)
    assert first.status_code == 200
    (key,) = redis.cached
    redis.cached[key] = '{"articles": []}'

    second = await api.get(path, params=params)
    assert second.status_code == 200
    assert second.json() == first.json()
    assert json.loads(redis.cached[key]) == first.json()
    assert len(upstream.calls) == 2


async def test_disabled_operation_skips_upstream(dictionary_api: DictionaryAPI) -> None:
    api, settings, redis, upstream, _ = dictionary_api
    settings.verbum = VerbumConfig(dictionary_ids=("tsbm", "klyshka"))
    assert (await api.get("/api/v1/translate", params={"query": "x"})).status_code == 503
    assert not upstream.calls
    assert not redis.cached


async def test_upstream_errors_are_not_cached(dictionary_api: DictionaryAPI) -> None:
    api, _, redis, upstream, _ = dictionary_api
    for failure in ("parse", "foreign", "duplicate", "unavailable", None):
        upstream.failure = failure
        response = await api.get("/api/v1/translate", params={"query": "x"})
        assert response.status_code == {None: 200, "unavailable": 503}.get(failure, 502)
        assert len(redis.cached) == int(failure is None)
    assert len(upstream.calls) == 5


async def test_translate_and_independent_pages(dictionary_api: DictionaryAPI) -> None:
    api, _, redis, upstream, _ = dictionary_api
    bodies: dict[int, object] = {}
    for page in (1, 1, 999, 999):
        response = await api.get("/api/v1/translate", params={"query": "  ХУТКА ", "page": page})
        assert response.status_code == 200
        body = response.json()
        assert body == bodies.setdefault(page, body)
        assert set(body) == {"query", "items", "suggestions", "pagination"}
        assert body["query"] == "хутка"
        assert body["suggestions"] == [f"rbs10:{page}"]
        assert body["pagination"] == {
            "requested_page": page,
            "upstream_current": 2 if page == 1 else 999,
            "upstream_total": 10,
            "upstream_relation": "upstream",
        }
        if page == 1:
            (item,) = body["items"]
            assert item["source"]["dictionary_id"] == "rbs10"
            assert item["source"]["dictionary_name"] == "Руска-беларускі слоўнік"
            assert set(item) == {
                "word",
                "source",
                "alternative_words",
                "homonym",
                "grammar",
                "phrases",
                "translations",
            }
        else:
            assert body["items"] == []

    assert upstream.calls == [("хутка", ("rbs10",), page) for page in (1, 999)]
    assert len(redis.cached) == redis.writes == 2
    for key, value in redis.cached.items():
        assert f":search:{PARSER_VERSION}:translate:" in key
        assert set(json.loads(value)) == {"query", "items", "suggestions", "pagination"}


async def test_validation_auth_and_openapi(dictionary_api: DictionaryAPI) -> None:
    api, _, redis, upstream, account = dictionary_api
    spec = (await api.get("/api/v1/openapi.json")).json()
    path = "/api/v1/translate"
    responses = spec["paths"][path]["get"]["responses"]
    assert set(responses) == {"200", "401", "403", "422", "429", "500", "502", "503"}
    assert responses["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/TranslateResponse"
    )
    assert responses["422"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/ErrorResponse"
    )

    assert (await api.get(path, headers={"Authorization": ""})).status_code == 401
    account.email_confirmed = False
    assert (await api.get(path, params={"query": "x"})).status_code == 403
    account.email_confirmed = True
    invalid_params: list[dict[str, str | int]] = [
        {},
        {"query": "\tx"},
        {"query": " "},
        {"query": "x", "page": 0},
    ]
    for params in invalid_params:
        rejected = await api.get(path, params=params)
        assert rejected.status_code == 422
        assert rejected.json() == {"detail": "Invalid request"}
    assert not redis.cached
    assert not upstream.calls
