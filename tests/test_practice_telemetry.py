from uuid import UUID, uuid7

import pytest
from opentelemetry.sdk.metrics.export import ExponentialHistogram, Histogram, InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.practice.models import Review
from tests.decks_support import DecksAPI


@pytest.mark.parametrize("trace_mode", ["sampled", "unsampled"])
async def test_practice_answer_telemetry(
    trace_mode: str,
    traced_decks_api: DecksAPI,
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, owner = traced_decks_api.client, traced_decks_api.owner
    deck = await client.post("decks/", headers=owner, json={"name": "PRIVATE_PRACTICE"})
    deck_id = deck.json()["id"]
    card = await client.post(
        f"decks/{deck_id}/cards/",
        headers=owner,
        json={"word": "PRIVATE_WORD", "meanings": [{"definition": "PRIVATE_MEANING"}]},
    )
    assert card.status_code == 201
    start = await client.post(
        "practice/sessions/", headers=owner, json={"deck_id": deck_id, "mode": "forward"}
    )
    session = start.json()
    path = f"practice/sessions/{session['id']}/answers/"
    event = str(uuid7())
    item = session["cards"][0]["id"]
    payload = {"event_id": event, "session_card_id": item, "grade": 4}

    # Fail only the transaction that has written this event, regardless of auth scopes.
    commit = AsyncSession.commit

    async def fail_answer_commit(db: AsyncSession) -> None:
        if await db.scalar(select(Review.id).where(Review.event_id == UUID(event))):
            raise RuntimeError("PRIVATE_COMMIT")
        await commit(db)

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "commit", fail_answer_commit)
        failed = await client.post(path, headers=owner, json=payload)
        assert failed.status_code == 500

    accepted = await client.post(path, headers=owner, json=payload)
    replay = await client.post(path, headers=owner, json=payload)
    changed = await client.post(path, headers=owner, json=payload | {"grade": 1})
    duplicate = await client.post(path, headers=owner, json=payload | {"event_id": str(uuid7())})
    assert accepted.status_code == replay.status_code == 200
    assert accepted.json() == replay.json()
    assert changed.status_code == duplicate.status_code == 409

    async def fail_conflict_rollback(db: AsyncSession) -> None:
        raise RuntimeError("PRIVATE_ROLLBACK")

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "rollback", fail_conflict_rollback)
        failed_conflict = await client.post(path, headers=owner, json=payload | {"grade": 1})
    assert failed_conflict.status_code == 500

    data = reader.get_metrics_data()
    assert data
    (duration,) = [
        metric.data
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == "slouka.practice.answer.duration"
    ]
    assert isinstance(duration, Histogram | ExponentialHistogram)
    assert len(duration.data_points) == 3
    assert {p.attributes["outcome"]: p.count for p in duration.data_points if p.attributes} == {
        "accepted": 1,
        "replay": 1,
        "conflict": 2,
    }
    finished = spans.get_finished_spans()
    exported = data.to_json() + "".join(s.to_json() for s in finished)
    for marker in ("PRIVATE_", event, item, deck_id, session["id"], card.json()["id"]):
        assert marker not in exported
    if trace_mode == "unsampled":
        assert not finished
        return

    failed_id = int(failed.headers["X-Request-ID"], 16)
    failed_trace = [s for s in finished if s.context and s.context.trace_id == failed_id]
    assert all((s.attributes or {}).get("practice.outcome") != "accepted" for s in failed_trace)
    (failed_answer,) = [s for s in failed_trace if s.name == "practice.answer"]
    assert failed_answer.status.status_code == StatusCode.ERROR
    (failed_tx,) = [
        s for s in failed_trace if s.name == "db.transaction" and s.parent == failed_answer.context
    ]
    children = {s.name: s for s in failed_trace if s.parent == failed_tx.context}
    assert children["db.commit"].status.status_code == StatusCode.ERROR
    rollback = children["db.rollback"]
    assert rollback.status.status_code == StatusCode.UNSET
    assert rollback.end_time is not None
    assert failed_tx.end_time is not None
    assert rollback.end_time <= failed_tx.end_time

    failed_conflict_id = int(failed_conflict.headers["X-Request-ID"], 16)
    failed_conflict_trace = [
        s for s in finished if s.context and s.context.trace_id == failed_conflict_id
    ]
    (failed_request,) = [s for s in failed_conflict_trace if s.kind == SpanKind.SERVER]
    assert failed_request.status.status_code == StatusCode.ERROR
    assert all("practice.outcome" not in (s.attributes or {}) for s in failed_conflict_trace)
    (failed_rollback,) = [s for s in failed_conflict_trace if s.name == "db.rollback"]
    assert failed_rollback.status.status_code == StatusCode.ERROR

    for response, outcome in (
        (accepted, "accepted"),
        (replay, "replay"),
        (changed, "conflict"),
        (duplicate, "conflict"),
    ):
        trace_id = int(response.headers["X-Request-ID"], 16)
        trace = [s for s in finished if s.context and s.context.trace_id == trace_id]
        (answer,) = [s for s in trace if s.name == "practice.answer"]
        (request,) = [s for s in trace if s.kind == SpanKind.SERVER]
        assert request.attributes
        assert request.attributes["practice.outcome"] == outcome
        (transaction,) = [
            s for s in trace if s.name == "db.transaction" and s.parent == answer.context
        ]
        completion = "db.rollback" if outcome == "conflict" else "db.commit"
        assert any(s.parent == transaction.context and s.name == completion for s in trace)
        stages = {
            s.name: s
            for s in trace
            if s.parent == transaction.context and s.name.startswith("practice.")
        }
        assert "practice.check_event" in stages
        if response in (replay, changed):
            assert "practice.save_review" not in stages
            assert "practice.lock_card" not in stages
            continue
        lock = stages["practice.lock_card"]
        assert [s.name for s in trace if s.parent == lock.context] == ["db.SELECT"]
        if response is accepted:
            assert {
                "practice.calculate_sm2",
                "practice.apply_progress",
                "practice.save_review",
                "practice.finish_session",
            } <= stages.keys()
        else:
            assert "practice.save_review" not in stages
