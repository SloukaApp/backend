import asyncio
import gc
import secrets
import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Protocol, cast
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import httpx
import logfire
import pytest
from fastapi import APIRouter, FastAPI
from opentelemetry.sdk.metrics.export import (
    ExponentialHistogram,
    Histogram,
    InMemoryMetricReader,
    Metric,
    MetricsData,
    Sum,
)
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from pydantic import SecretStr, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src import main
from src.core.config import LogfireConfig, PostgresConfig, RedisConfig, Settings
from src.core.dependencies import get_uow
from src.core.redis import redis_call
from src.core.request_context import current_request_id
from src.core.telemetry import runtime, stage
from src.modules.auth.dependencies import get_auth_service
from src.modules.auth.errors import InvalidAccessError
from tests.telemetry_support import local_export

EXTERNAL = "a" * 32
IP = "192.0.2.47"
HEADERS = {
    "X-Request-ID": EXTERNAL,
    "traceparent": f"00-{EXTERNAL}-bbbbbbbbbbbbbbbb-01",
    "tracestate": "vendor=PRIVATE_CANARY",
    "Authorization": "Bearer PRIVATE_CANARY",
}


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    for signal in ("TRACES", "METRICS", "LOGS"):
        monkeypatch.setenv(f"OTEL_{signal}_EXPORTER", "none")
    config = Settings.model_construct(
        redis=RedisConfig.model_validate({"dsn": "redis://localhost"}),
        db=PostgresConfig.model_validate({"dsn": "postgresql+asyncpg://localhost/test"}),
        logfire=LogfireConfig(enabled=True, token=SecretStr(secrets.token_hex())),
    )
    monkeypatch.setattr(main, "get_settings", lambda: config)
    return config


def exported_metrics(data: MetricsData) -> dict[str, Metric]:
    return {
        metric.name: metric
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }


def counter_data(metric: Metric) -> Sum:
    assert isinstance(metric.data, Sum), metric.name
    return metric.data


def duration_data(metric: Metric) -> Histogram | ExponentialHistogram:
    assert isinstance(metric.data, Histogram | ExponentialHistogram), metric.name
    return metric.data


def trace_id(span: ReadableSpan) -> str:
    assert span.context is not None
    return f"{span.context.trace_id:032x}"


def assert_http_metrics(
    reader: InMemoryMetricReader, expected: dict[tuple[str, str, int], int]
) -> None:
    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    counts = counter_data(metrics["http.server.requests"]).data_points
    durations = duration_data(metrics["http.server.request.duration"]).data_points
    assert len(counts) == len(durations) == len(expected)
    for (method, route, status), count in expected.items():
        labels = {
            "http.request.method": method,
            "http.route": route,
            "http.response.status_code": status,
        }
        (counter,) = [p for p in counts if p.attributes == labels]
        (duration,) = [p for p in durations if p.attributes == labels]
        assert counter.value == duration.count == count
    (active,) = counter_data(metrics["http.server.active_requests"]).data_points
    assert active.value == 0


@pytest.fixture
async def app(
    settings: Settings,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[FastAPI]:
    monkeypatch.setattr(logfire, "configure", local_export(logfire.configure, spans, reader))
    application = main.create_app()
    application.dependency_overrides[get_uow] = lambda: AsyncMock()
    auth = SimpleNamespace(
        authenticate=AsyncMock(side_effect=InvalidAccessError),
        login=AsyncMock(side_effect=InvalidAccessError),
    )
    application.dependency_overrides[get_auth_service] = lambda: auth
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(IP, 1234)),
        base_url="http://test",
        headers=HEADERS,
    ) as api:
        yield api


class ModeRequest(Protocol):
    param: str


@pytest.fixture
def mode(request: ModeRequest, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> str:
    mode = request.param
    settings.logfire.enabled = mode != "off"
    settings.logfire.sample_ratio = 0 if mode == "unsampled" else 1
    if mode == "noop":
        monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    return mode


@pytest.mark.parametrize("mode", ["off", "noop", "unsampled", "sampled"], indirect=True)
async def test_server_ids_and_error_traces(
    mode: str,
    app: FastAPI,
    client: httpx.AsyncClient,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    @app.get("/failure")
    async def failure() -> None:
        with stage("test.failure"):
            raise RuntimeError("PRIVATE_CANARY")

    responses = [await client.get("/failure?q=PRIVATE_CANARY") for _ in range(2)]
    assert all(r.status_code == 500 for r in responses)
    returned = {r.headers["X-Request-ID"] for r in responses}
    assert len(returned) == 2
    assert EXTERNAL not in returned
    assert all(len(x) == 32 and int(x, 16) for x in returned)
    if mode in ("sampled", "unsampled"):
        assert_http_metrics(reader, {("GET", "/failure", 500): 2})
    assert current_request_id() is None
    finished = spans.get_finished_spans()
    serialized = "".join(s.to_json() for s in finished)
    for marker in ("PRIVATE_CANARY", EXTERNAL, IP):
        assert marker not in serialized
    if mode != "sampled":
        assert not finished
        return
    roots = [s for s in finished if s.parent is None]
    assert {trace_id(s) for s in roots} == returned
    assert all((s.attributes or {})["http.response.status_code"] == 500 for s in roots)
    failures = [s for s in finished if s.name == "test.failure"]
    assert {trace_id(s) for s in failures} == returned
    assert all(s.status.status_code == StatusCode.ERROR for s in roots + failures)


@pytest.fixture
def sampling(settings: Settings, root_ratio: float, detail_ratio: float) -> None:
    settings.logfire.sample_ratio = root_ratio
    settings.logfire.detail_sample_ratio = detail_ratio


@pytest.mark.usefixtures("sampling")
@pytest.mark.parametrize(
    ("root_ratio", "detail_ratio", "kept", "detailed"),
    [(1.0, 0.1, 20, 2), (1.0, 0.0, 20, 0), (0.5, 0.5, 10, 5)],
)
async def test_detail_sampling_keeps_nested_spans_together(
    app: FastAPI,
    client: httpx.AsyncClient,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
    kept: int,
    detailed: int,
) -> None:
    @app.get("/details")
    async def details(fail: bool) -> None:
        with stage("test.work"), redis_call("GET"):
            pass
        with stage("test.finish"):
            if fail:
                raise RuntimeError("PRIVATE_CANARY")

    # TraceIdRatioBased compares the low 64 bits. Use midpoints of 20 equal buckets.
    ids = [f"{((2 * i + 1) << 64) // 40:032x}" for i in range(20)]
    sequence = iter(ids)
    monkeypatch.setattr("src.core.middleware.request_id.token_hex", lambda _: next(sequence))
    for i, request_id in enumerate(ids):
        response = await client.get("/details", params={"fail": bool(i % 2)})
        assert response.headers["X-Request-ID"] == request_id
        assert response.status_code == (500 if i % 2 else 200)

    assert_http_metrics(reader, {("GET", "/details", 200): 10, ("GET", "/details", 500): 10})
    # Runtime warnings for slow asyncio callbacks use a separate Logfire scope.
    finished = [
        s
        for s in spans.get_finished_spans()
        if s.instrumentation_scope and s.instrumentation_scope.name == "slouka.http"
    ]
    assert {trace_id(s) for s in finished} == set(ids[:kept])
    for i, request_id in enumerate(ids[:kept]):
        trace = [s for s in finished if trace_id(s) == request_id]
        (root,) = [s for s in trace if s.parent is None]
        assert root.kind == SpanKind.SERVER
        assert root.start_time is not None
        assert root.end_time is not None
        assert root.end_time > root.start_time
        assert (root.attributes or {})["http.response.status_code"] == (500 if i % 2 else 200)
        assert (root.status.status_code == StatusCode.ERROR) == bool(i % 2)
        children = sorted(s.name for s in trace if s.parent is not None)
        assert children == (["redis.GET", "test.finish", "test.work"] if i < detailed else [])


@pytest.fixture
def partial_sampling(settings: Settings) -> None:
    settings.logfire.sample_ratio = 0.1


@pytest.mark.usefixtures("partial_sampling")
async def test_partial_sampling_keeps_whole_traces_and_counts_every_request(
    app: FastAPI,
    client: httpx.AsyncClient,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    @app.get("/sample")
    async def sample() -> None:
        with stage("test.work"):
            pass

    total = 1000
    ids = {(await client.get("/sample")).headers["X-Request-ID"] for _ in range(total)}
    assert len(ids) == total
    finished = spans.get_finished_spans()
    roots = {trace_id(s) for s in finished if s.parent is None}
    # Wide bounds accommodate random variation around 100 sampled requests.
    assert 30 <= len(roots) <= 170
    assert roots < ids
    assert {trace_id(s) for s in finished if s.name == "test.work"} == roots
    data = reader.get_metrics_data()
    assert data
    (counter,) = counter_data(exported_metrics(data)["http.server.requests"]).data_points
    assert counter.value == total


@pytest.mark.parametrize("mode", ["unsampled", "sampled"], indirect=True)
async def test_duration_and_count_by_route(
    mode: str,
    app: FastAPI,
    client: httpx.AsyncClient,
    reader: InMemoryMetricReader,
    spans: InMemorySpanExporter,
) -> None:
    @app.get("/slow/{item_id}")
    async def slow() -> None:
        await asyncio.sleep(0.02)

    for item_id in ("PRIVATE_CANARY", str(UUID(int=1))):
        assert (await client.get(f"/slow/{item_id}?q=PRIVATE_CANARY")).status_code == 200
    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    (counter,) = counter_data(metrics["http.server.requests"]).data_points
    (duration,) = duration_data(metrics["http.server.request.duration"]).data_points
    assert (
        counter.attributes
        == duration.attributes
        == {
            "http.request.method": "GET",
            "http.route": "/slow/{item_id}",
            "http.response.status_code": 200,
        }
    )
    assert counter.value == duration.count == 2
    assert metrics["http.server.request.duration"].unit == "s"
    assert duration.sum >= 0.039
    assert "PRIVATE_CANARY" not in data.to_json()
    if mode == "unsampled":
        assert not spans.get_finished_spans()


@pytest.fixture
def early_limits(settings: Settings) -> None:
    settings.rate_limit.api_ip_max_requests = 1
    settings.rate_limit.search_ip_max_requests = 1
    settings.rate_limit.login_ip_max_attempts = 1


@pytest.mark.usefixtures("api_redis", "early_limits")
@pytest.mark.parametrize("mode", ["off", "unsampled", "sampled"], indirect=True)
@pytest.mark.parametrize(
    ("method", "path", "first_status", "expected"),
    [
        ("GET", "/api/v1/words", 401, {"search_ip"}),
        ("POST", "/api/v1/auth/login", 422, {"api_ip", "login_ip"}),
    ],
)
async def test_early_rejection_reports_exhausted_budgets(
    mode: str,
    method: str,
    path: str,
    first_status: int,
    expected: set[str],
    client: httpx.AsyncClient,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    first = await client.request(method, path)
    denied = await client.request(method, path + "?query=PRIVATE_CANARY")
    assert (first.status_code, denied.status_code) == (first_status, 429)
    assert int(denied.headers["Retry-After"]) > 0
    request_id = denied.headers["X-Request-ID"]
    assert len(request_id) == 32
    assert int(request_id, 16)
    assert request_id not in {EXTERNAL, first.headers["X-Request-ID"]}
    finished = spans.get_finished_spans()
    if mode == "off":
        assert not finished
        return
    data = reader.get_metrics_data()
    assert data
    metrics = exported_metrics(data)
    assert_http_metrics(reader, {(method, path, status): 1 for status in (first_status, 429)})
    rejections = counter_data(metrics["slouka.rate_limit.rejections"]).data_points
    assert len(rejections) == len(expected)
    for budget in expected:
        (point,) = [p for p in rejections if p.attributes == {"budget": budget}]
        assert point.value == 1
    serialized = data.to_json() + "".join(s.to_json() for s in finished)
    for marker in ("PRIVATE_CANARY", EXTERNAL, IP, "rate_limit:{rate_limit}"):
        assert marker not in serialized
    if mode == "unsampled":
        assert not finished
        return
    denied_trace = [s for s in finished if trace_id(s) == request_id]
    (root,) = [s for s in denied_trace if s.parent is None]
    assert root.attributes
    assert root.attributes["http.response.status_code"] == 429
    budgets = root.attributes["rate_limit.budgets"]
    assert isinstance(budgets, (list, tuple))
    assert set(budgets) == expected
    assert any(s.name == "rate_limit.check" for s in denied_trace)
    if first_status == 401:
        assert any(
            s.name == "auth.authenticate" and trace_id(s) == first.headers["X-Request-ID"]
            for s in finished
        )


async def test_concurrent_requests(
    app: FastAPI, client: httpx.AsyncClient, reader: InMemoryMetricReader
) -> None:
    entered = [asyncio.Event(), asyncio.Event()]
    release = [asyncio.Event(), asyncio.Event()]

    @app.get("/hold/{index}")
    async def hold(index: int) -> str | None:
        entered[index].set()
        _ = await release[index].wait()
        return current_request_id()

    def active() -> float:
        data = reader.get_metrics_data()
        assert data
        (point,) = counter_data(exported_metrics(data)["http.server.active_requests"]).data_points
        return point.value

    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        tasks: list[asyncio.Task[httpx.Response]] = []
        for i in range(2):
            tasks.append(group.create_task(client.get(f"/hold/{i}")))
            _ = await entered[i].wait()
            assert active() == i + 1
        for i, task in enumerate(tasks):
            release[i].set()
            response = await task
            assert response.json() == response.headers["X-Request-ID"]
            assert active() == 1 - i
    assert tasks[0].result().json() != tasks[1].result().json()


async def test_route_fallbacks(
    app: FastAPI,
    client: httpx.AsyncClient,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    @app.get("/read-only")
    async def read_only() -> None:
        pass

    @app.get("/items/{item_id}/")
    async def item(item_id: int) -> int:
        return item_id

    responses = [
        await client.get("/items/PRIVATE_CANARY"),
        await client.get("/PRIVATE_CANARY"),
        await client.post("/read-only"),
        await client.get("/items/PRIVATE_CANARY/"),
        await client.options(
            "/api/v1/words",
            headers={"Origin": "http://localhost:8000", "Access-Control-Request-Method": "GET"},
        ),
    ]
    assert [r.status_code for r in responses] == [307, 404, 405, 422, 200]
    assert_http_metrics(
        reader,
        {
            ("GET", "/items/{item_id}/", 307): 1,
            ("GET", "unmatched", 404): 1,
            ("POST", "/read-only", 405): 1,
            ("GET", "/items/{item_id}/", 422): 1,
            ("OPTIONS", "/api/v1/words", 200): 1,
        },
    )
    routes = {
        trace_id(s): (s.attributes or {})["http.route"]
        for s in spans.get_finished_spans()
        if s.parent is None
    }
    assert [routes[r.headers["X-Request-ID"]] for r in responses] == [
        "/items/{item_id}/",
        "unmatched",
        "/read-only",
        "/items/{item_id}/",
        "/api/v1/words",
    ]


@pytest.fixture
def api_redis(settings: Settings, redis_test_server: tuple[Redis, RedisConfig]) -> None:
    settings.redis = redis_test_server[1]


@pytest.mark.usefixtures("api_redis")
async def test_included_router_groups_deck_ids(
    client: httpx.AsyncClient,
    reader: InMemoryMetricReader,
    spans: InMemorySpanExporter,
) -> None:
    ids = [str(UUID(int=i)) for i in (1, 2)]
    for deck_id in ids:
        response = await client.get(f"/api/v1/decks/{deck_id}/cards/")
        assert response.status_code == 401
    data = reader.get_metrics_data()
    assert data
    (counter,) = counter_data(exported_metrics(data)["http.server.requests"]).data_points
    assert counter.value == 2
    assert counter.attributes
    assert counter.attributes["http.route"] == "/api/v1/decks/{deck_id}/cards/"
    serialized = data.to_json() + "".join(s.to_json() for s in spans.get_finished_spans())
    assert all(deck_id not in serialized for deck_id in ids)


@pytest.fixture
def login_limit(settings: Settings) -> None:
    settings.rate_limit.login_max_attempts = 1


@pytest.mark.usefixtures("api_redis", "login_limit")
async def test_auth_rejection(
    client: httpx.AsyncClient, spans: InMemorySpanExporter, reader: InMemoryMetricReader
) -> None:
    payload = {"email": "reader@example.test", "password": "PRIVATE_CANARY"}
    for expected in (401, 429):
        response = await client.post("/api/v1/auth/login", json=payload)
        assert response.status_code == expected
    data = reader.get_metrics_data()
    assert data
    assert_http_metrics(
        reader, {("POST", "/api/v1/auth/login", status): 1 for status in (401, 429)}
    )
    (rejection,) = counter_data(exported_metrics(data)["slouka.rate_limit.rejections"]).data_points
    assert rejection.attributes == {"budget": "login_account_ip"}
    assert rejection.value == 1
    serialized = data.to_json() + "".join(s.to_json() for s in spans.get_finished_spans())
    for marker in (*payload.values(), IP, "rate_limit:{rate_limit}"):
        assert marker not in serialized


def test_export_requires_token_and_valid_ratio() -> None:
    assert not LogfireConfig().enabled
    with pytest.raises(ValidationError):
        _ = LogfireConfig(enabled=True)
    with pytest.raises(ValidationError):
        _ = LogfireConfig(detail_sample_ratio=1.1)
    with pytest.raises(ValidationError) as invalid:
        _ = LogfireConfig.model_validate({"sample_ratio": 2, "token": "PRIVATE_CANARY"})
    assert "PRIVATE_CANARY" not in str(invalid.value)


@pytest.mark.parametrize("token", ["", " ", "a b", "a,b", "a\nb", "a\rb", "a\tb", "a\x7f", "é"])
def test_invalid_export_token_is_hidden(token: str) -> None:
    value = f"PRIVATE_CANARY{token}" if token else ""
    with pytest.raises(ValidationError) as invalid:
        _ = LogfireConfig.model_validate({"enabled": True, "token": value})
    assert "PRIVATE_CANARY" not in str(invalid.value)


async def test_shared_router_uses_each_prefix(
    app: FastAPI, client: httpx.AsyncClient, reader: InMemoryMetricReader
) -> None:
    router = APIRouter()

    @router.get("/items/{item_id}")
    async def item() -> None:
        pass

    prefixes = ("/first", "/second")
    for prefix in prefixes:
        app.include_router(router, prefix=prefix)
    for prefix in prefixes:
        response = await client.get(f"{prefix}/items/PRIVATE_CANARY")
        assert response.status_code == 200
    assert_http_metrics(
        reader, {("GET", f"{prefix}/items/{{item_id}}", 200): 1 for prefix in prefixes}
    )


async def test_redis_failure_before_routing(
    app: FastAPI,
    client: httpx.AsyncClient,
    reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = cast(Redis, app.state.redis)
    monkeypatch.setattr(redis, "eval", AsyncMock(side_effect=RedisError("PRIVATE_CANARY")))
    response = await client.get("/api/v1/words")
    assert response.status_code == 503
    assert_http_metrics(reader, {("GET", "/api/v1/words", 503): 1})
    data = reader.get_metrics_data()
    assert data
    assert "slouka.rate_limit.rejections" not in exported_metrics(data)
    (failed,) = duration_data(exported_metrics(data)["slouka.redis.client.duration"]).data_points
    assert failed.attributes == {"operation": "EVAL", "outcome": "error"}


@pytest.mark.usefixtures("api_redis")
@pytest.mark.parametrize("mode", ["sampled", "unsampled"], indirect=True)
async def test_redis_client_times_and_pool_timeout(
    mode: str,
    app: FastAPI,
    client: httpx.AsyncClient,
    reader: InMemoryMetricReader,
    spans: InMemorySpanExporter,
) -> None:
    redis = cast(Redis, app.state.redis)
    pool = redis.connection_pool
    pool.max_connections = 1
    assert (await client.get("/api/v1/words")).status_code == 401
    async with redis.client():
        assert (await client.get("/api/v1/words")).status_code == 503

    data = reader.get_metrics_data()
    assert data
    points = duration_data(exported_metrics(data)["slouka.redis.client.duration"]).data_points
    for op in ("EVAL", "pool.acquire"):
        for outcome in ("ok", "timeout"):
            (point,) = [p for p in points if p.attributes == {"operation": op, "outcome": outcome}]
            assert point.count == 1
            if outcome == "timeout":
                assert point.sum >= 0.09
    finished = spans.get_finished_spans()
    if mode == "sampled":
        commands = [s for s in finished if s.name == "redis.EVAL"]
        assert len(commands) == 2
        for command in commands:
            (checkout,) = [s for s in finished if s.parent == command.context]
            assert checkout.name == "redis.pool.acquire"
            assert checkout.attributes
            assert command.attributes
            assert checkout.attributes["redis.outcome"] == command.attributes["redis.outcome"]
    else:
        assert not finished
    exported = data.to_json() + "".join(s.to_json() for s in finished)
    for value in (IP, "rate_limit:{rate_limit}", "PRIVATE_CANARY", "No connection available"):
        assert value not in exported


def _block_loop() -> None:
    time.sleep(0.04)


@pytest.mark.parametrize("mode", ["off", "unsampled", "sampled"], indirect=True)
async def test_runtime_lifecycle_and_safe_slow_callbacks(
    mode: str,
    settings: Settings,
    reader: InMemoryMetricReader,
    spans: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(logfire, "configure", local_export(logfire.configure, spans, reader))
    monkeypatch.setattr(runtime, "_LOOP_INTERVAL", 0.005)
    application = main.create_app()

    initial_callbacks = list(gc.callbacks)

    async def block() -> None:
        _block_loop()

    async with application.router.lifespan_context(application):
        tasks = [t for t in asyncio.all_tasks() if t.get_name().startswith("slouka.")]
        if mode == "off":
            assert not tasks
            assert gc.callbacks == initial_callbacks
            return
        assert len(gc.callbacks) == len(initial_callbacks) + 1
        assert {t.get_name() for t in tasks} == {
            "slouka.loop_lag",
            "slouka.redis_latency",
            "slouka.gc",
        }
        await asyncio.sleep(0)
        await asyncio.create_task(block(), name="PRIVATE_CANARY")
        await asyncio.sleep(0.015)
        data = reader.get_metrics_data()
        assert data
        (point,) = duration_data(exported_metrics(data)["slouka.event_loop.lag"]).data_points
        assert not point.attributes
        assert point.max >= 0.02
        if mode == "sampled":
            warnings = [s for s in spans.get_finished_spans() if "blocked for" in s.name]
            assert warnings
            assert all("PRIVATE_CANARY" not in s.to_json() for s in warnings)
            assert any((s.attributes or {}).get("name") == "callback" for s in warnings)
    assert all(t.cancelled() for t in tasks)
    assert gc.callbacks == initial_callbacks


async def test_gc_samples_are_bounded_by_generation_and_drained_outside_callbacks(
    settings: Settings,
    reader: InMemoryMetricReader,
    spans: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.logfire.sample_ratio = 0
    monkeypatch.setattr(logfire, "configure", local_export(logfire.configure, spans, reader))
    # Drive the same observer deterministically, isolated from real GC in the test runner.
    callbacks = []
    monkeypatch.setattr(runtime, "gc", SimpleNamespace(callbacks=callbacks))
    monkeypatch.setattr(runtime, "_GC_BUFFER_SIZE", 2)
    monkeypatch.setattr(runtime, "_GC_INTERVAL", 0.005)
    clock = iter([10.0, 10.25, 11.0, 11.01, 12.0, 12.02, 13.0, 13.03])
    monkeypatch.setattr(runtime, "perf_counter", lambda: next(clock))
    app = main.create_app()
    async with app.router.lifespan_context(app):
        (observe,) = callbacks
        for generation, collected in [(2, 8), (0, 1), (0, 2), (0, 3)]:
            observe("start", {"generation": generation})
            observe("stop", {"generation": generation, "collected": collected, "uncollectable": 1})
        data = reader.get_metrics_data()
        assert data is None or "slouka.gc.duration" not in exported_metrics(data)
        async with asyncio.timeout(2):
            while True:
                await asyncio.sleep(0.01)
                data = reader.get_metrics_data()
                if data and "slouka.gc.duration" in exported_metrics(data):
                    break
        metrics = exported_metrics(data)
        histogram = metrics["slouka.gc.duration"]
        assert histogram.unit == "s"
        young, full = sorted(
            duration_data(histogram).data_points, key=lambda p: p.attributes["generation"]
        )
        assert young.attributes == {"generation": 0}
        assert young.count == 2
        assert young.sum == pytest.approx(0.05)
        assert full.attributes == {"generation": 2}
        assert full.count == 1
        assert full.max == pytest.approx(0.25)
        for name, expected in {
            "collections": {0: 2, 2: 1},
            "collected": {0: 5, 2: 8},
            "uncollectable": {0: 2, 2: 1},
            "dropped": {0: 1, 2: 0},
        }.items():
            points = counter_data(metrics[f"slouka.gc.{name}"]).data_points
            assert {p.attributes["generation"]: p.value for p in points} == expected
    assert not callbacks


async def test_gc_pending_sample_is_drained_on_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    callbacks = []
    monkeypatch.setattr(runtime, "gc", SimpleNamespace(callbacks=callbacks))
    metrics = MagicMock()
    async with runtime.monitor_runtime(MagicMock(), MagicMock(), metrics):
        (observe,) = callbacks
        observe("start", {"generation": 1})
        observe("stop", {"generation": 1, "collected": 3, "uncollectable": 0})
        metrics.gc_collected.add.assert_not_called()
    assert not callbacks
    metrics.gc_collected.add.assert_called_once_with(3, {"generation": 1})


async def test_redis_history_uses_completed_seconds_and_deduplicates(
    app: FastAPI, reader: InMemoryMetricReader
) -> None:
    metrics = app.state.telemetry.metrics
    redis = MagicMock(spec=Redis)
    pipe = redis.pipeline.return_value.__aenter__.return_value
    pipe.execute_command = MagicMock()

    def history(now: int, peak: int) -> list[object]:
        # Only the aof-write series has events, with a growing peak in second 100.
        rows = [[80, 99], [98, 6], [100, peak]]
        return [(now, 0), *(rows if e == "aof-write" else [] for e in runtime._EVENTS)]

    pipe.execute = AsyncMock(side_effect=[history(100, 9), history(101, 27), history(101, 27)])
    since = await runtime._collect_spikes(redis, metrics, None)
    assert since == 100
    since = await runtime._collect_spikes(redis, metrics, since)
    assert await runtime._collect_spikes(redis, metrics, since) == 101
    redis.pipeline.assert_called_with(transaction=False)
    pipe.execute_command.assert_any_call("LATENCY HISTORY", "aof-write")
    data = reader.get_metrics_data()
    assert data
    (point,) = duration_data(exported_metrics(data)["slouka.redis.server.spike"]).data_points
    assert point.attributes == {"event": "aof-write"}
    assert point.count == 2
    assert point.sum == pytest.approx(0.033)


@pytest.mark.usefixtures("api_redis")
async def test_redis_monitor_recovers_without_request_spans(
    app: FastAPI,
    reader: InMemoryMetricReader,
    spans: InMemorySpanExporter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = cast(Redis, app.state.redis)
    metrics = app.state.telemetry.metrics
    original = runtime._collect_spikes
    polled = asyncio.Event()
    calls = 0

    async def collect(client: Redis, instruments: runtime.Metrics, since: int | None) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RedisError("PRIVATE_CANARY")
        assert since is None
        result = await original(client, instruments, since)
        polled.set()
        return result

    monkeypatch.setattr(runtime, "_collect_spikes", collect)
    monkeypatch.setattr(runtime, "_POLL_SECONDS", 0.01)
    monitor = asyncio.create_task(runtime._monitor_redis(redis, metrics))
    try:
        async with asyncio.timeout(2):
            await polled.wait()
    finally:
        monitor.cancel()
        with pytest.raises(asyncio.CancelledError):
            await monitor
    data = reader.get_metrics_data()
    assert data
    exported = exported_metrics(data)
    polls = counter_data(exported["slouka.redis.server.polls"]).data_points
    assert {p.attributes["outcome"]: p.value for p in polls} == {"error": 1, "ok": 1}
    assert "slouka.redis.client.duration" not in exported
    assert not any(s.name.startswith("redis.") for s in spans.get_finished_spans())
    assert "PRIVATE_CANARY" not in data.to_json()
