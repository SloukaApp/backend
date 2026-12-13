import asyncio
import secrets
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Protocol, cast
from unittest.mock import AsyncMock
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
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from pydantic import SecretStr, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src import main
from src.core.config import LogfireConfig, PostgresConfig, RedisConfig, Settings, get_settings
from src.core.dependencies import get_uow
from src.core.request_context import current_request_id
from src.core.telemetry import stage
from src.modules.auth.dependencies import get_auth_service
from src.modules.auth.errors import InvalidAccessError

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


@pytest.fixture
def spans() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def reader() -> InMemoryMetricReader:
    return InMemoryMetricReader()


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


def local_export[**P](
    configure: Callable[P, logfire.Logfire],
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> Callable[P, logfire.Logfire]:
    # Keep the SDK configuration and lifespan, redirect only the exporters.
    def configure_local(*args: P.args, **kwargs: P.kwargs) -> logfire.Logfire:
        _ = kwargs.pop("token", None)
        kwargs.update(
            send_to_logfire=False,
            additional_span_processors=[SimpleSpanProcessor(spans)],
            metrics=logfire.MetricsOptions(additional_readers=[reader]),
        )
        return configure(*args, **kwargs)

    return configure_local


@pytest.fixture
async def app(
    settings: Settings,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[FastAPI]:
    monkeypatch.setattr(logfire, "configure", local_export(logfire.configure, spans, reader))
    application = main.create_app()
    application.dependency_overrides[get_settings] = lambda: settings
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
def search_limits(settings: Settings) -> None:
    settings.rate_limit.api_ip_max_requests = 1
    settings.rate_limit.search_ip_max_requests = 1


@pytest.mark.usefixtures("api_redis", "search_limits")
@pytest.mark.parametrize("mode", ["off", "unsampled", "sampled"], indirect=True)
async def test_early_rejection_reports_both_budgets(
    mode: str,
    client: httpx.AsyncClient,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> None:
    path = "/api/v1/search"
    first = await client.get(path)
    denied = await client.get(path + "?query=PRIVATE_CANARY")
    assert (first.status_code, denied.status_code) == (401, 429)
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
    assert_http_metrics(reader, {("GET", path, status): 1 for status in (401, 429)})
    rejections = counter_data(metrics["slouka.rate_limit.rejections"]).data_points
    assert len(rejections) == 2
    for budget in ("api_ip", "search_ip"):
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
    assert set(budgets) == {"api_ip", "search_ip"}
    assert any(s.name == "rate_limit.check" for s in denied_trace)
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
            "/api/v1/search",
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
            ("OPTIONS", "/api/v1/search", 200): 1,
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
        "/api/v1/search",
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
    response = await client.get("/api/v1/search")
    assert response.status_code == 503
    assert_http_metrics(reader, {("GET", "/api/v1/search", 503): 1})
    data = reader.get_metrics_data()
    assert data
    assert "slouka.rate_limit.rejections" not in exported_metrics(data)
