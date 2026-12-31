import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from unittest.mock import AsyncMock
from uuid import UUID, uuid7

import httpx
import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import RateLimitConfig, RedisConfig
from src.core.middleware import rate_limit
from src.modules.search import cache, repository
from src.modules.search.dto import WordDetail, WordPage, WordQuery
from src.modules.users.dto import UserState
from tests.test_search_http import RedisDouble, dictionary_api_context, dictionary_settings

WORDS = "/api/v1/words"
WORD_ID = uuid7()
DETAIL = f"{WORDS}/{WORD_ID}"


def word_page(query: str = "каса́", limit: int = 20, offset: int = 0) -> WordPage:
    return WordPage.model_validate(
        {
            "query": query,
            "items": [
                {
                    "id": WORD_ID,
                    "lemma": "каса́",
                    "homonym": "II",
                    "part_of_speech": "noun",
                    "preview": "Прылада для касьбы.",
                    "matches": [
                        {"kind": "lemma", "spelling": "каса́"},
                        {
                            "kind": "form",
                            "spelling": "каса́",
                            "tag": "N",
                            "features": {"case": "nom"},
                        },
                    ],
                }
            ],
            "total": 4,
            "limit": limit,
            "offset": offset,
            "suggestions": ["ко́сы"],
        }
    )


def word_detail(word_id: UUID = WORD_ID) -> WordDetail:
    return WordDetail.model_validate(
        {
            "id": word_id,
            "lemma": "каса́",
            "homonym": "II",
            "part_of_speech": "noun",
            "sources": [
                {
                    "source": "tsbm",
                    "version": "1977–1984",
                    "attribution": "Тлумачальны слоўнік беларускай мовы",
                    "locator": "42#2",
                    "lemma": "каса́",
                    "homonym": "II",
                    "grammar": "ж.",
                    "part_of_speech": "noun",
                    "tag": None,
                    "features": {},
                    "labels": [],
                    "phrases": ["Знайшла каса на камень."],
                    "related": ["касе́ц"],
                }
            ],
            "spellings": ["каса́"],
            "forms": [
                {
                    "spelling": "ко́сы",
                    "tag": "N",
                    "variant": "a",
                    "kind": None,
                    "features": {"number": "pl"},
                    "locator": "1019133",
                }
            ],
            "senses": [
                {
                    "number": 1,
                    "definitions": [
                        {
                            "source": "tsbm",
                            "locator": "42#2",
                            "text": "Прылада для касьбы.",
                            "number": "1",
                            "labels": ["ж."],
                            "notes": [],
                            "examples": [{"text": "Вастрыць касу.", "citation": "Прыклад."}],
                            "reference": None,
                            "reference_number": None,
                        }
                    ],
                }
            ],
            "synonyms": [
                {
                    "source": "klyshka",
                    "locator": "15",
                    "members": [
                        {"spelling": "каса́", "label": None, "word_id": word_id},
                        {"spelling": "літо́ўка", "label": "абл.", "word_id": None},
                    ],
                }
            ],
        }
    )


class Projection:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.release = AsyncMock(return_value=uuid7())
        self.lookup = AsyncMock(return_value=word_page())
        self.detail = AsyncMock(return_value=word_detail())
        monkeypatch.setattr(repository, "active_release_id", self.release)
        monkeypatch.setattr(repository, "lookup", self.lookup)
        monkeypatch.setattr(repository, "detail", self.detail)


@pytest.fixture
def projection(monkeypatch: pytest.MonkeyPatch) -> Projection:
    return Projection(monkeypatch)


@dataclass
class WordsAPI:
    client: httpx.AsyncClient
    redis: RedisDouble
    session: AsyncMock
    account: UserState
    db: Projection


@pytest.fixture
async def words_api(
    monkeypatch: pytest.MonkeyPatch, projection: Projection
) -> AsyncIterator[WordsAPI]:
    redis = RedisDouble()
    session = AsyncMock(spec=AsyncSession)
    async with dictionary_api_context(
        monkeypatch, dictionary_settings(), redis, lambda: session
    ) as (api, upstream, account):
        upstream.failure = "unavailable"
        yield WordsAPI(api, redis, session, account, projection)
        assert not upstream.calls


async def test_cold_and_warm_words_preserve_readings_and_source_data(words_api: WordsAPI) -> None:
    api = words_api.client
    db = words_api.db
    params: dict[str, str | int] = {"query": "  КАСА́  ", "limit": 1, "offset": 1}
    page = word_page(limit=1, offset=1)
    db.lookup.return_value = page
    for _ in range(2):
        response = await api.get(WORDS, params=params)
        assert response.status_code == 200
        assert response.json() == page.model_dump(mode="json")
        detail = await api.get(DETAIL)
        assert detail.status_code == 200
        assert detail.json() == word_detail().model_dump(mode="json")

    release_id = db.release.return_value
    db.lookup.assert_awaited_once_with(
        words_api.session, release_id, WordQuery(query="каса́", limit=1, offset=1)
    )
    db.detail.assert_awaited_once_with(words_api.session, release_id, WORD_ID)
    assert db.release.await_count == 4
    assert words_api.session.commit.await_count == words_api.session.close.await_count == 4
    assert words_api.redis.writes == 2
    for key in words_api.redis.cached:
        assert all(value not in key for value in ("каса", str(WORD_ID), str(release_id)))


async def test_empty_page_is_cacheable_and_inputs_are_distinct(words_api: WordsAPI) -> None:
    db = words_api.db
    queries = (
        WordQuery(query="каса"),
        WordQuery(query="каса́"),
        WordQuery(query="ка́са"),
        WordQuery(query="каса", limit=100),
        WordQuery(query="каса", offset=2147483647),
    )
    for data in queries:
        page = WordPage(**data.model_dump(), items=[], total=0, suggestions=["каса́"])
        db.lookup.return_value = page
        for _ in range(2):
            response = await words_api.client.get(WORDS, params=data.model_dump(exclude_unset=True))
            assert response.status_code == 200
            assert response.json() == page.model_dump(mode="json")

    assert [call.args[2] for call in db.lookup.await_args_list] == list(queries)
    assert words_api.redis.writes == len(queries)


async def test_release_version_and_id_isolate_cached_words(
    words_api: WordsAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = words_api.client
    db = words_api.db
    other_id = uuid7()
    for index in range(3):
        if index == 1:
            db.release.return_value = uuid7()
        if index == 2:
            monkeypatch.setattr(cache, "WORD_CACHE_VERSION", "next")
        db.lookup.return_value = word_page().model_copy(update={"suggestions": [str(index)]})
        page = await api.get(WORDS, params={"query": "каса́"})
        assert page.json()["suggestions"] == [str(index)]
        for word_id in (WORD_ID, other_id):
            db.detail.return_value = word_detail(word_id)
            detail = await api.get(f"{WORDS}/{word_id}")
            assert detail.json()["id"] == str(word_id)
    assert db.lookup.await_count == 3
    assert db.detail.await_count == 6
    assert words_api.redis.writes == 9


async def test_unavailable_release_cannot_serve_stale_hits(words_api: WordsAPI) -> None:
    api = words_api.client
    assert (await api.get(WORDS, params={"query": "каса́"})).status_code == 200
    assert (await api.get(DETAIL)).status_code == 200
    words_api.db.release.return_value = None
    for path in (f"{WORDS}?query=каса́", DETAIL):
        unavailable = await api.get(path)
        assert unavailable.status_code == 503
        assert unavailable.json() == {"detail": "Dictionary service unavailable"}
    assert words_api.redis.writes == 2
    assert words_api.session.rollback.await_count == 2


async def test_missing_word_is_not_cached(words_api: WordsAPI) -> None:
    words_api.db.detail.return_value = None
    for _ in range(2):
        missing = await words_api.client.get(DETAIL)
        assert missing.status_code == 404
        assert missing.json() == {"detail": "Word not found"}
    assert words_api.db.detail.await_count == 2
    assert not words_api.redis.cached


@pytest.mark.parametrize("stage", ["release", "lookup", "detail", "commit"])
async def test_database_failure_is_unavailable(words_api: WordsAPI, stage: str) -> None:
    if stage == "commit":
        words_api.session.commit.side_effect = ConnectionError("PRIVATE")
    else:
        getattr(words_api.db, stage).side_effect = SQLAlchemyError("PRIVATE")
    response = await words_api.client.get(DETAIL if stage == "detail" else f"{WORDS}?query=каса́")
    assert response.status_code == 503
    assert response.json() == {"detail": "Dictionary service unavailable"}
    words_api.session.rollback.assert_awaited_once()
    words_api.session.close.assert_awaited_once()
    assert not words_api.redis.cached


@pytest.mark.parametrize("operation", ["get", "set"])
async def test_cache_outage_is_safe(
    words_api: WordsAPI, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    monkeypatch.setattr(words_api.redis, operation, AsyncMock(side_effect=RedisError("PRIVATE")))
    for path in (f"{WORDS}?query=каса́", DETAIL):
        response = await words_api.client.get(path)
        assert response.status_code == 503
        assert response.json() == {"detail": "Search cache unavailable"}
    assert not words_api.redis.cached
    if operation == "get":
        words_api.db.lookup.assert_not_awaited()
        words_api.db.detail.assert_not_awaited()


async def test_invalid_cached_detail_is_replaced(words_api: WordsAPI) -> None:
    first = await words_api.client.get(DETAIL)
    (key,) = words_api.redis.cached
    words_api.redis.cached[key] = word_page().model_dump_json()
    response = await words_api.client.get(DETAIL)
    assert response.status_code == 200
    assert response.json() == first.json()
    assert words_api.redis.writes == 2


async def test_confirmed_auth_and_validation_precede_lookup(words_api: WordsAPI) -> None:
    api = words_api.client
    for path in (f"{WORDS}?query=каса́", DETAIL):
        assert (await api.get(path, headers={"Authorization": ""})).status_code == 401
        words_api.account.email_confirmed = False
        assert (await api.get(path)).status_code == 403
        words_api.account.email_confirmed = True
    # The four early checks ran. No unverified identity spent an account allowance.
    assert words_api.redis.eval.await_count == 4
    for query in (
        "",
        "?query=%09x",
        "?query=%20",
        "?query=" + "x" * 201,
        "?query=x&limit=0",
        "?query=x&limit=101",
        "?query=x&offset=-1",
        "?query=x&offset=2147483648",
        "?query=x&page=1",
        "/bad-uuid",
    ):
        rejected = await api.get(WORDS + query)
        assert rejected.status_code == 422
        assert rejected.json() == {"detail": "Invalid request"}
    words_api.db.release.assert_not_awaited()
    assert not words_api.redis.cached


async def test_word_routes_replace_search_and_synonyms(words_api: WordsAPI) -> None:
    api = words_api.client
    paths = (await api.get("/api/v1/openapi.json")).json()["paths"]
    for path in ("/api/v1/search", "/api/v1/synonyms"):
        assert path not in paths
        assert (await api.get(path, params={"query": "каса́"})).status_code == 404
    for path, model, params in (
        (WORDS, "WordPageResponse", ["query", "limit", "offset"]),
        (WORDS + "/{word_id}", "WordDetailResponse", ["word_id"]),
    ):
        operation = paths[path]["get"]
        assert [p["name"] for p in operation["parameters"]] == params
        assert operation["security"] == [{"HTTPBearer": []}]
        responses = operation["responses"]
        codes = {"200", "401", "403", "422", "429", "500", "503"}
        if path != WORDS:
            codes.add("404")
        assert set(responses) == codes
        for code, response in responses.items():
            ref = response["content"]["application/json"]["schema"]["$ref"]
            assert ref.endswith("/" + (model if code == "200" else "ErrorResponse"))


async def test_word_routes_share_ip_budget_including_cache_hits(
    monkeypatch: pytest.MonkeyPatch,
    projection: Projection,
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    settings = dictionary_settings()
    settings.redis = config
    settings.rate_limit = RateLimitConfig(search_ip_max_requests=3)
    async with dictionary_api_context(
        monkeypatch, settings, redis, lambda: AsyncMock(spec=AsyncSession)
    ) as (api, upstream, _):
        params = {"query": "каса́"}
        first = await api.get(WORDS, params=params)
        cached = await api.get(WORDS, params=params)
        assert first.status_code == cached.status_code == 200
        assert cached.json() == first.json()
        assert (await api.get(DETAIL)).status_code == 200
        for path in (DETAIL, WORDS):
            blocked = await api.get(path)
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) > 0
        assert projection.release.await_count == 3
        assert projection.lookup.await_count == 1
        assert not upstream.calls
        assert (await api.get("/api/v1/translate", params=params)).status_code == 200


async def test_only_word_route_shapes_use_the_dictionary_ip_budget(
    monkeypatch: pytest.MonkeyPatch,
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    settings = dictionary_settings()
    settings.redis = config
    settings.rate_limit = RateLimitConfig(api_ip_max_requests=1, search_ip_max_requests=1)
    async with dictionary_api_context(
        monkeypatch, settings, redis, lambda: AsyncMock(spec=AsyncSession)
    ) as (api, _, _):
        assert (await api.get(f"{WORDS}/a/b")).status_code == 404
        assert (await api.post(WORDS)).status_code == 429
        assert (await api.get(f"{WORDS}/bad-uuid")).status_code == 422
        assert (await api.get(WORDS)).status_code == 429


async def test_account_follows_reader_across_ips_and_preserves_general_budget(
    monkeypatch: pytest.MonkeyPatch,
    projection: Projection,
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    settings = dictionary_settings()
    settings.redis = config
    settings.rate_limit = RateLimitConfig(
        api_ip_max_requests=1, search_ip_max_requests=4, search_account_max_requests=2
    )
    network = "shared"
    monkeypatch.setattr(rate_limit, "get_client_ip", lambda request: network)
    async with dictionary_api_context(
        monkeypatch, settings, redis, lambda: AsyncMock(spec=AsyncSession)
    ) as (api, upstream, account):
        first, second = account.id, uuid7()
        lookup = f"{WORDS}?query=каса́"
        assert (await api.get(lookup)).status_code == 200
        assert (await api.get(DETAIL)).status_code == 200
        denied = await api.get(lookup)
        assert denied.status_code == 429
        assert int(denied.headers["Retry-After"]) > 0

        # The account denial consumed IP slot 3. A different reader can use slot 4.
        account.id = second
        assert (await api.get(lookup)).status_code == 200
        projection.lookup.assert_awaited_once()
        assert (await api.get(DETAIL)).status_code == 429
        invalid = await api.get(f"{WORDS}/bad-id", headers={"Authorization": ""})
        assert invalid.status_code == 429
        translation = "/api/v1/translate?query=собака"
        assert (await api.get(translation)).status_code == 200
        assert (await api.get(translation)).status_code == 429
        assert len(upstream.calls) == 1

        network = "other"
        account.id = first
        assert (await api.get(DETAIL)).status_code == 429
        account.id = second
        assert (await api.get(DETAIL)).status_code == 200
        assert (await api.get(lookup)).status_code == 429
        projection.detail.assert_awaited_once()
        assert projection.release.await_count == 4


async def test_general_exhaustion_does_not_block_words_and_invalid_queries_count(
    monkeypatch: pytest.MonkeyPatch,
    projection: Projection,
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    settings = dictionary_settings()
    settings.redis = config
    settings.rate_limit = RateLimitConfig(api_ip_max_requests=1, search_account_max_requests=2)
    async with dictionary_api_context(
        monkeypatch, settings, redis, lambda: AsyncMock(spec=AsyncSession)
    ) as (api, _, account):
        translation = "/api/v1/translate?query=собака"
        assert (await api.get(translation)).status_code == 200
        assert (await api.get(translation)).status_code == 429
        assert (await api.get(DETAIL)).status_code == 200
        assert (await api.get(f"{WORDS}?query=x&limit=0")).status_code == 422
        assert (await api.get(DETAIL)).status_code == 429
        account.id = uuid7()
        assert (await api.get(DETAIL)).status_code == 200
        assert projection.release.await_count == 2
        projection.detail.assert_awaited_once()


@pytest.mark.parametrize("scope", ["ip", "account"])
async def test_one_concurrent_word_request_wins_last_slot_and_recovers(
    scope: str,
    monkeypatch: pytest.MonkeyPatch,
    projection: Projection,
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    settings = dictionary_settings()
    settings.redis = config
    settings.rate_limit = RateLimitConfig(
        search_ip_max_requests=2 if scope == "ip" else 60,
        search_account_max_requests=2 if scope == "account" else 30,
        search_ip_window_seconds=2,
        search_account_window_seconds=2,
    )
    async with dictionary_api_context(
        monkeypatch, settings, redis, lambda: AsyncMock(spec=AsyncSession)
    ) as (api, _, _):
        assert (await api.get(DETAIL)).status_code == 200
        lookup = f"{WORDS}?query=каса́"
        results = await asyncio.gather(*(api.get(path) for path in (lookup, DETAIL) * 3))
        assert sorted(r.status_code for r in results) == [200] + [429] * 5
        assert projection.release.await_count == 2
        retries = [int(r.headers["Retry-After"]) for r in results if r.status_code == 429]
        assert 1 <= min(retries) <= max(retries) <= 4
        await asyncio.sleep(max(retries))
        assert (await api.get(lookup)).status_code == 200


async def test_account_limiter_fails_closed_before_reading_cached_detail(
    words_api: WordsAPI,
) -> None:
    assert (await words_api.client.get(DETAIL)).status_code == 200
    words_api.redis.eval.side_effect = [0, RedisError("PRIVATE")]
    failed = await words_api.client.get(DETAIL)
    assert failed.status_code == 503
    assert "PRIVATE" not in failed.text
    words_api.db.release.assert_awaited_once()
