from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid7

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from redis.exceptions import RedisError

from src import main
from src.core.config import PostgresConfig, RedisConfig, Settings
from src.core.dependencies import get_uow
from src.modules.auth.dependencies import get_auth_service
from src.modules.search.verbum import VerbumClient
from tests.test_search_http import RedisDouble, VerbumDouble
from tests.test_telemetry import counter_data, duration_data, exported_metrics, trace_id
from tests.test_words_http import WORD_ID, Projection

ACCOUNT_ID = uuid7()


@pytest.fixture
def decks_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    # Use the shared telemetry lifespan without requiring a live database.
    config = Settings.model_construct(
        redis=RedisConfig.model_validate({"dsn": "redis://localhost"}),
        db=PostgresConfig.model_validate({"dsn": "postgresql+asyncpg://localhost/test"}),
    )
    monkeypatch.setattr(main, "get_settings", lambda: config)
    return config


@pytest.fixture
def cache(telemetry_app: FastAPI, telemetry_client: httpx.AsyncClient) -> RedisDouble:
    redis = RedisDouble()
    telemetry_app.state.redis = redis
    account = SimpleNamespace(id=ACCOUNT_ID, email_confirmed=True)
    auth = SimpleNamespace(authenticate=AsyncMock(return_value=(None, account)))
    telemetry_app.dependency_overrides[get_uow] = lambda: AsyncMock()
    telemetry_app.dependency_overrides[get_auth_service] = lambda: auth
    telemetry_client.headers["Authorization"] = "Bearer PRIVATE_TOKEN"
    return redis


async def test_translation_cache_and_retry_telemetry(
    telemetry_app: FastAPI,
    telemetry_client: httpx.AsyncClient,
    traced_settings: Settings,
    cache: RedisDouble,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    upstream = VerbumDouble()

    def respond(request: httpx.Request) -> httpx.Response:
        upstream.failure = None if upstream.calls else "unavailable"
        return upstream.respond(request)

    params = {"query": "private_query"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        telemetry_app.state.verbum_client = VerbumClient(client, traced_settings.verbum)
        cold = await telemetry_client.get("translate", params=params)
        warm = await telemetry_client.get("translate", params=params)
    assert cold.status_code == warm.status_code == 200
    assert cold.json() == warm.json()
    assert cache.writes == 1
    finished = spans.get_finished_spans()
    miss = [s for s in finished if trace_id(s) == cold.headers["X-Request-ID"]]
    hit = [s for s in finished if trace_id(s) == warm.headers["X-Request-ID"]]
    for trace, outcome in ((miss, "miss"), (hit, "hit")):
        names = [s.name for s in trace]
        assert names.index("rate_limit.check") < names.index("auth.authenticate")
        assert names.index("auth.authenticate") < names.index("search.cache.read")
        (read,) = [s for s in trace if s.name == "search.cache.read"]
        assert read.attributes
        assert read.attributes["cache.outcome"] == outcome
    assert [s.name for s in hit if s.name.startswith("search.")] == ["search.cache.read"]
    (verbum,) = [s for s in miss if s.name == "search.verbum"]
    (parse,) = [s for s in miss if s.name == "search.parse"]
    assert parse.attributes
    assert parse.attributes["search.article_count"] == 1
    assert "search.cache.write" in {s.name for s in miss}
    children = [s for s in miss if s.parent == verbum.context]
    assert [s.name for s in children] == [
        "search.verbum.attempt",
        "search.verbum.backoff",
        "search.verbum.attempt",
    ]
    assert [s.attributes["http.response.status_code"] for s in children[::2] if s.attributes] == [
        503,
        200,
    ]
    assert children[0].status.status_code == StatusCode.ERROR
    assert children[2].status.status_code == StatusCode.UNSET
    assert verbum.status.status_code == StatusCode.UNSET

    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    redis_calls = duration_data(metrics["slouka.redis.client.duration"]).data_points
    assert {p.attributes["operation"]: p.count for p in redis_calls} == {
        "EVAL": 2,
        "GET": 2,
        "SET": 1,
    }
    assert all(p.attributes["outcome"] == "ok" for p in redis_calls)
    reads = counter_data(metrics["slouka.search.cache.reads"]).data_points
    durations = duration_data(metrics["slouka.search.duration"]).data_points
    assert len(reads) == len(durations) == 2
    for outcome in ("hit", "miss"):
        labels = {"operation": "translate", "outcome": outcome}
        assert [p.value for p in reads if p.attributes == labels] == [1]
        assert [p.count for p in durations if p.attributes == labels] == [1]
    (call,) = duration_data(metrics["slouka.search.verbum.duration"]).data_points
    assert call.attributes == {"operation": "translate"}
    assert call.count == 1
    assert call.sum >= 0.19
    exported = data.to_json() + "".join(s.to_json() for s in finished)
    for value in ("private_query", "PRIVATE_TOKEN", *cache.cached):
        assert value not in exported


@pytest.mark.parametrize(
    ("path", "operation", "read_stage"),
    [
        ("words?query=private_query", "words", "search.lookup"),
        (f"words/{WORD_ID}", "word_detail", "search.detail"),
    ],
)
async def test_local_telemetry_has_bounded_labels_and_no_verbum(
    path: str,
    operation: str,
    read_stage: str,
    telemetry_client: httpx.AsyncClient,
    cache: RedisDouble,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Projection(monkeypatch)
    cold = await telemetry_client.get(path)
    warm = await telemetry_client.get(path)
    assert cold.status_code == warm.status_code == 200
    assert cache.writes == 1
    finished = spans.get_finished_spans()
    for response, outcome in ((cold, "miss"), (warm, "hit")):
        trace = [s for s in finished if trace_id(s) == response.headers["X-Request-ID"]]
        names = [s.name for s in trace]
        ip, account = (i for i, name in enumerate(names) if name == "rate_limit.check")
        assert ip < names.index("auth.authenticate") < account < names.index("search.release")
        assert names.index("search.release") < names.index("search.cache.read")
        assert (read_stage in names) == (outcome == "miss")
        assert not any(name.startswith("search.verbum") for name in names)

    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    assert "slouka.search.verbum.duration" not in metrics
    reads = counter_data(metrics["slouka.search.cache.reads"]).data_points
    durations = duration_data(metrics["slouka.search.duration"]).data_points
    for outcome in ("hit", "miss"):
        labels = {"operation": operation, "outcome": outcome}
        assert [p.value for p in reads if p.attributes == labels] == [1]
        assert [p.count for p in durations if p.attributes == labels] == [1]
    exported = data.to_json() + "".join(s.to_json() for s in finished)
    for value in (
        "private_query",
        "PRIVATE_TOKEN",
        str(ACCOUNT_ID),
        str(WORD_ID),
        str(db.release.return_value),
        *cache.cached,
    ):
        assert value not in exported


async def test_word_account_rejection_has_one_safe_reason_and_skips_cache(
    telemetry_client: httpx.AsyncClient,
    cache: RedisDouble,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    cache.eval.side_effect = [0, [7, 1]]
    denied = await telemetry_client.get(f"words/{WORD_ID}")
    assert denied.status_code == 429
    assert denied.headers["Retry-After"] == "7"
    finished = spans.get_finished_spans()
    (root,) = [s for s in finished if s.parent is None]
    assert root.attributes
    assert root.attributes["http.response.status_code"] == 429
    assert list(root.attributes["rate_limit.budgets"]) == ["search_account"]
    assert not any(s.name.startswith("search.") for s in finished)
    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    (point,) = counter_data(metrics["slouka.rate_limit.rejections"]).data_points
    assert point.value == 1
    assert point.attributes == {"budget": "search_account"}
    assert "slouka.search.cache.reads" not in metrics
    exported = data.to_json() + "".join(s.to_json() for s in finished)
    for marker in (str(ACCOUNT_ID), str(WORD_ID), "PRIVATE_TOKEN", "rate_limit:{rate_limit}"):
        assert marker not in exported


async def test_cache_read_failure_and_early_rejection_are_not_misses(
    telemetry_client: httpx.AsyncClient,
    cache: RedisDouble,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache.eval.side_effect = [[1, 1], 0]
    monkeypatch.setattr(cache, "get", AsyncMock(side_effect=RedisError("PRIVATE_FAILURE")))
    params = {"query": "private_query"}
    limited = await telemetry_client.get("translate", params=params)
    failed = await telemetry_client.get("translate", params=params)
    assert (limited.status_code, failed.status_code) == (429, 503)
    finished = spans.get_finished_spans()
    (read,) = [s for s in finished if s.name == "search.cache.read"]
    assert trace_id(read) == failed.headers["X-Request-ID"]
    assert read.attributes
    assert read.attributes["cache.outcome"] == "error"
    assert not any(s.name == "search.verbum" for s in finished)
    assert all("PRIVATE_FAILURE" not in s.to_json() for s in finished)
    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    (error,) = counter_data(metrics["slouka.search.cache.reads"]).data_points
    failed = duration_data(metrics["slouka.redis.client.duration"]).data_points
    assert any(p.attributes == {"operation": "GET", "outcome": "error"} for p in failed)
    assert error.attributes == {"operation": "translate", "outcome": "error"}
    assert error.value == 1
    assert "slouka.search.verbum.duration" not in metrics
    (duration,) = duration_data(metrics["slouka.search.duration"]).data_points
    assert duration.attributes == error.attributes
    assert duration.count == 1


@pytest.mark.parametrize("trace_mode", ["unsampled"])
async def test_terminal_verbum_failure_counts_full_request_without_traces(
    telemetry_app: FastAPI,
    telemetry_client: httpx.AsyncClient,
    traced_settings: Settings,
    cache: RedisDouble,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    upstream = VerbumDouble()
    upstream.failure = "unavailable"
    config = traced_settings.verbum.model_copy(update={"max_retries": 1})
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream.respond)) as client:
        telemetry_app.state.verbum_client = VerbumClient(client, config)
        response = await telemetry_client.get("translate", params={"query": "private_query"})
    assert response.status_code == 503
    assert len(upstream.calls) == 2
    assert cache.writes == 0
    assert not spans.get_finished_spans()
    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    (call,) = duration_data(metrics["slouka.search.verbum.duration"]).data_points
    (search,) = duration_data(metrics["slouka.search.duration"]).data_points
    (http,) = duration_data(metrics["http.server.request.duration"]).data_points
    assert search.attributes == {"operation": "translate", "outcome": "miss"}
    assert call.count == search.count == http.count == 1
    assert call.sum >= 0.19
    assert call.sum <= search.sum == http.sum
