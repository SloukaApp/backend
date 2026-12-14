import httpx
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from tests.decks_support import DecksAPI


def _trace(spans: InMemorySpanExporter, response: httpx.Response) -> list[ReadableSpan]:
    trace_id = int(response.headers["X-Request-ID"], 16)
    return [s for s in spans.get_finished_spans() if s.context and s.context.trace_id == trace_id]


def _children(trace: list[ReadableSpan], parent: ReadableSpan) -> list[str]:
    return [s.name for s in trace if s.parent == parent.context]


async def test_card_creation_traces_ownership_write_and_transaction_outcome(
    traced_decks_api: DecksAPI, spans: InMemorySpanExporter
) -> None:
    client, owner = traced_decks_api.client, traced_decks_api.owner
    deck = await client.post("decks/", headers=owner, json={"name": "PRIVATE_DECK"})
    assert deck.status_code == 201
    deck_id = deck.json()["id"]
    path = f"decks/{deck_id}/cards/"
    payload = {
        "word": "PRIVATE_WORD",
        "meanings": [{"definition": "PRIVATE_DEFINITION", "examples": ["PRIVATE_EXAMPLE"]}],
    }
    created = await client.post(path, headers=owner, json=payload)
    conflict = await client.post(path, headers=owner, json=payload)
    denied = await client.post(path, headers=traced_decks_api.other, json=payload)
    assert (created.status_code, conflict.status_code, denied.status_code) == (201, 409, 404)

    for response in (created, conflict, denied):
        trace = _trace(spans, response)
        (service,) = [s for s in trace if s.name == "decks.create_card"]
        # Authentication commits a separate read transaction in this same trace.
        (transaction,) = [s for s in trace if s.context == service.parent]
        assert transaction.name == "db.transaction"
        stages = _children(trace, transaction)
        assert stages == (
            ["decks.create_card", "decks.response", "db.commit"]
            if response is created
            else ["decks.create_card", "db.rollback"]
        )
        (check,) = [s for s in trace if s.name == "decks.check_ownership"]
        assert _children(trace, check) == ["db.SELECT"]
        expected = ["decks.check_ownership"]
        if response is not denied:
            expected.append("decks.save_card")
            (save,) = [s for s in trace if s.name == "decks.save_card"]
            assert "db.INSERT" in _children(trace, save)
        if response is created:
            expected.append("decks.card_result")
        assert _children(trace, service) == expected

    card = created.json()
    card_path = f"{path}{card['id']}"
    read = await client.get(card_path, headers=owner)
    edited = await client.patch(f"{card_path}/note", headers=owner, json={"note": "PRIVATE_NOTE"})
    assert read.status_code == edited.status_code == 200
    for response, operation in ((deck, "create_deck"), (read, "get_card"), (edited, "update_note")):
        names = {s.name for s in _trace(spans, response)}
        assert {f"decks.{operation}", "decks.response"} <= names

    exported = "\n".join(s.to_json() for s in spans.get_finished_spans())
    meaning = card["meanings"][0]
    assert "PRIVATE_" not in exported
    for identifier in (deck_id, card["id"], meaning["id"], meaning["examples"][0]["id"]):
        assert identifier not in exported
        assert identifier.replace("-", "") not in exported
