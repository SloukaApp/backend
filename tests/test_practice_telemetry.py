from uuid import uuid7

import pytest
from opentelemetry.sdk.metrics.export import ExponentialHistogram, Histogram, InMemoryMetricReader
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import Settings
from tests.decks_support import DecksAPI


@pytest.fixture(params=[True, False])
def sampled(request: pytest.FixtureRequest, traced_settings: Settings) -> bool:
    enabled = bool(request.param)
    traced_settings.logfire.sample_ratio = float(enabled)
    return enabled


async def test_practice_answer_telemetry(
    sampled: bool,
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

    # Authentication commits first. A failed second commit must not count as accepted.
    commit = AsyncSession.commit
    commits = 0

    async def fail_answer_commit(db: AsyncSession) -> None:
        nonlocal commits
        commits += 1
        if commits == 2:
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
    if not sampled:
        assert not finished
        return

    for response, outcome in (
        (accepted, "accepted"),
        (replay, "replay"),
        (changed, "conflict"),
        (duplicate, "conflict"),
    ):
        trace_id = int(response.headers["X-Request-ID"], 16)
        trace = [s for s in finished if s.context and s.context.trace_id == trace_id]
        (answer,) = [s for s in trace if s.name == "practice.answer"]
        assert answer.attributes
        assert answer.attributes["practice.outcome"] == outcome
        (transaction,) = [s for s in trace if s.context == answer.parent]
        assert transaction.name == "db.transaction"
        completion = "db.rollback" if outcome == "conflict" else "db.commit"
        assert any(s.parent == transaction.context and s.name == completion for s in trace)
        stages = {s.name: s for s in trace if s.parent == answer.context}
        assert "practice.check_event" in stages
        if response in (replay, changed):
            assert set(stages) == {"practice.check_event"}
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
