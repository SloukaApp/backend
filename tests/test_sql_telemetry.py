import asyncio

import pytest
from fastapi import FastAPI
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from sqlalchemy import text

from tests.decks_support import DecksAPI
from tests.test_telemetry import duration_data, exported_metrics


async def test_concurrent_sql_spans_follow_request_and_close_on_conflict(
    traced_decks_api: DecksAPI, spans: InMemorySpanExporter
) -> None:
    api = traced_decks_api
    payload = {"name": "PRIVATE_SQL_CANARY"}
    responses = await asyncio.gather(
        api.client.post("decks/", headers=api.owner, json=payload),
        api.client.post("decks/", headers=api.owner, json=payload),
    )
    assert sorted(r.status_code for r in responses) == [201, 409]
    finished = spans.get_finished_spans()
    sql = [s for s in finished if s.kind == SpanKind.CLIENT]
    # Setup writes outside the HTTP scope must not create standalone SQL traces.
    ids = {int(r.headers["X-Request-ID"], 16) for r in responses}
    assert {s.context.trace_id for s in sql if s.context} == ids
    for response in responses:
        trace_id = int(response.headers["X-Request-ID"], 16)
        trace = [s for s in finished if s.context and s.context.trace_id == trace_id]
        operations = [s for s in trace if s.kind == SpanKind.CLIENT]
        (root,) = [s for s in trace if s.parent is None]
        assert root.attributes
        assert root.attributes["db.query_count"] == len(operations)
        assert root.attributes["db.select_count"] == sum(s.name == "db.SELECT" for s in operations)
        assert root.attributes["db.duration"] > 0
        assert any(s.name == "db.SELECT" for s in operations)
        (insert,) = [s for s in operations if s.name == "db.INSERT"]
        assert (insert.status.status_code == StatusCode.ERROR) == (response.status_code == 409)
        assert not insert.events
        assert insert.status.description is None
        for operation in operations:
            assert operation.parent is not None
            (parent,) = [s for s in trace if s.context == operation.parent]
            assert parent.kind == SpanKind.INTERNAL
            assert operation.start_time is not None
            assert operation.end_time is not None
            assert operation.end_time > operation.start_time
            attrs = operation.attributes or {}
            assert attrs["db.system.name"] == "postgresql"
            assert attrs["db.operation.name"] in {"SELECT", "INSERT"}
            assert operation.name == f"db.{attrs['db.operation.name']}"

    created = next(r for r in responses if r.status_code == 201)
    exported = "".join(s.to_json() for s in finished)
    for marker in (
        payload["name"],
        created.json()["id"],
        "postgresql+asyncpg://",
        "INSERT INTO",
        "FROM users",
        "UniqueViolation",
        "duplicate key",
    ):
        assert marker not in exported


@pytest.mark.parametrize("trace_mode", ["disabled", "unsampled", "root_only"])
async def test_sql_respects_request_sampling_and_disabled_telemetry(
    traced_decks_api: DecksAPI,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
    trace_mode: str,
) -> None:
    api = traced_decks_api
    response = await api.client.post("decks/", headers=api.owner, json={"name": "test"})
    assert response.status_code == 201
    if trace_mode == "root_only":
        trace_id = int(response.headers["X-Request-ID"], 16)
        (root,) = [
            s for s in spans.get_finished_spans() if s.context and s.context.trace_id == trace_id
        ]
        assert root.kind == SpanKind.SERVER
        assert root.attributes
        assert root.attributes["db.query_count"] >= 2
    else:
        assert not spans.get_finished_spans()
    if trace_mode != "disabled":
        data = reader.get_metrics_data()
        assert data
        metrics = exported_metrics(data)
        (queries,) = duration_data(metrics["slouka.db.queries"]).data_points
        (duration,) = duration_data(metrics["slouka.db.duration"]).data_points
        assert queries.count == duration.count == 1
        assert queries.sum >= 2
        assert duration.sum > 0
        assert (
            queries.attributes
            == duration.attributes
            == {
                "http.request.method": "POST",
                "http.route": "/api/v1/decks/",
            }
        )


async def test_update_delete_and_opaque_sql(
    telemetry_app: FastAPI, traced_decks_api: DecksAPI, spans: InMemorySpanExporter
) -> None:
    api = traced_decks_api

    @telemetry_app.get("/api/v1/test-opaque-sql")
    async def opaque_sql() -> None:
        async with api.sessions() as session:
            await session.execute(text("SELECT 'PRIVATE_RAW_SQL'"))

    created = await api.client.post("decks/", headers=api.owner, json={"name": "original"})
    assert created.status_code == 201
    path = f"decks/{created.json()['id']}"
    updated = await api.client.patch(path, headers=api.owner, json={"name": "renamed"})
    deleted = await api.client.delete(path, headers=api.owner)
    raw = await api.client.get("test-opaque-sql")
    assert (updated.status_code, deleted.status_code, raw.status_code) == (200, 204, 200)
    for response, operation in ((updated, "UPDATE"), (deleted, "DELETE"), (raw, "OTHER")):
        trace_id = int(response.headers["X-Request-ID"], 16)
        (sql,) = [
            s
            for s in spans.get_finished_spans()
            if s.context and s.context.trace_id == trace_id and s.name == f"db.{operation}"
        ]
        assert sql.kind == SpanKind.CLIENT
        assert sql.attributes
        assert sql.attributes["db.operation.name"] == operation
    assert all("PRIVATE_RAW_SQL" not in s.to_json() for s in spans.get_finished_spans())
