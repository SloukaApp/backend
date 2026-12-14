import asyncio

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from src.core.config import Settings
from tests.decks_support import DecksAPI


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


@pytest.fixture(params=["disabled", "unsampled"])
def without_sql_traces(request: pytest.FixtureRequest, traced_settings: Settings) -> None:
    if request.param == "disabled":
        traced_settings.logfire.enabled = False
    else:
        traced_settings.logfire.sample_ratio = 0


@pytest.mark.usefixtures("without_sql_traces")
async def test_sql_respects_request_sampling_and_disabled_telemetry(
    traced_decks_api: DecksAPI, spans: InMemorySpanExporter
) -> None:
    api = traced_decks_api
    response = await api.client.post("decks/", headers=api.owner, json={"name": "test"})
    assert response.status_code == 201
    assert not spans.get_finished_spans()
