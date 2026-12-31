import argparse
import json
import sys
from functools import partial
from io import StringIO
from uuid import uuid7

import httpx
import pytest

from tests.test_words_http import WORD_ID, word_detail, word_page
from tests.word_acceptance import __main__ as probe
from tests.word_acceptance.cases import CASES, Case


def test_sample_checks_misses_order_and_stress() -> None:
    cases = {case.query: case for case in CASES}
    assert len(cases) == len(CASES) == 50
    assert {c.query for c in CASES if c.old_top3 is not None} == {
        "слова",
        "каса",
        "сабакамі",
        "неіснуючаесловаслоўка",
    }
    page = word_page()
    case = cases[page.query]
    second = page.items[0].model_copy(update={"id": uuid7(), "lemma": "ка́са"})
    page.items.append(second)
    page.total = 2
    assert probe.check_page(case, page) == []
    page.items.reverse()
    assert probe.check_page(case, page) == ["order"]
    page.items.clear()
    page.total = 0
    assert "missing каса́" in probe.check_page(case, page)
    page.query = "белару"
    assert probe.check_page(cases[page.query], page) == ["missing prefix suggestion"]
    page.suggestions = ["белару́с"]
    assert probe.check_page(cases[page.query], page) == []


def test_mixed_readings_and_homonyms_are_checked_separately() -> None:
    case = Case("косы", ("ко́сы", "каса́"), ("lemma", "form"), homonyms=("1", "2"))
    page = word_page(query=case.query)
    first = page.items[0]
    first.lemma = "ко́сы"
    first.homonym = None
    for number in case.homonyms:
        item = first.model_copy(deep=True)
        item.id = uuid7()
        item.lemma = "каса́"
        item.homonym = number
        item.matches = [item.matches[1]]
        page.items.append(item)
    page.total = len(page.items)
    assert probe.check_page(case, page) == []
    page.items[1].matches[0].kind = "variant"
    page.items[2].homonym = "1"
    assert probe.check_page(case, page) == ["homonyms", "wrong match for каса́"]


def test_two_passes_share_one_card_and_check_sources(
    capsys: pytest.CaptureFixture[str],
) -> None:
    requests: list[str] = []
    page = word_page()
    page.total = 1
    detail = word_detail()

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == probe.WORDS:
            page.query = request.url.params["query"]
            return httpx.Response(200, content=page.model_dump_json())
        if len(requests) == 6:
            detail.sources.clear()
        return httpx.Response(200, content=detail.model_dump_json())

    cases = (Case("каса", ("каса",)), Case("каса́", ("каса́",), sources=("tsbm",)))
    with httpx.Client(
        base_url="https://test.invalid", transport=httpx.MockTransport(handle)
    ) as api:
        assert probe.run(api, 0, cases) == 1
    assert requests == [probe.WORDS] * 4 + [f"{probe.WORDS}/{WORD_ID}"] * 2
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert [sample["n"] for sample in result["timings"].values()] == [2, 2, 1, 1]
    assert "detail_2 каса́ II missing tsbm" in result["errors"]
    assert "detail_2 каса́ II changed" in result["errors"]
    assert probe.percentiles(list(range(1, 21))) == {"n": 20, "p50_ms": 10, "p95_ms": 19}


@pytest.mark.parametrize(
    "value",
    ["http://api.invalid", "https://user@api.invalid", "https://api.invalid/path", "//api.invalid"],
)
def test_origin_rejects_untrusted_destinations(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        probe.origin(value)


@pytest.mark.parametrize("code", [302, 401, 403, 429])
def test_cli_stops_without_disclosing_token_or_body(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], code: int
) -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(code, headers={"Location": "https://other.invalid"}, text="PRIVATE")

    monkeypatch.setattr(
        httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(handle))
    )
    monkeypatch.setattr(sys, "argv", ["probe", "http://127.0.0.1:8000", "--delay", "0"])
    monkeypatch.setattr(sys, "stdin", StringIO("FAKE.TOKEN\n"))
    assert probe.main() == 1
    assert len(requests) == 1
    assert requests[0].url.host == "127.0.0.1"
    assert requests[0].headers["Authorization"] == "Bearer FAKE.TOKEN"
    captured = capsys.readouterr()
    assert "FAKE" not in captured.out + captured.err
    assert "PRIVATE" not in captured.out + captured.err
    assert json.loads(captured.out)["errors"] == [f"search_1 сабакамі HTTP {code}"]


def test_valid_empty_result_and_invalid_response_have_distinct_outcomes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    case = Case("неіснуючаесловаслоўка", ())
    page = word_page(query=case.query)
    page.total = 0
    page.items.clear()
    page.suggestions.clear()
    replies = iter([page.model_dump_json()] * 3 + ['{"error":"PRIVATE"}'])

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=next(replies))

    with httpx.Client(
        base_url="https://test.invalid", transport=httpx.MockTransport(handle)
    ) as api:
        assert probe.run(api, 0, (case,)) == 0
        assert probe.run(api, 0, (case,)) == 1
    output = capsys.readouterr().out
    assert "PRIVATE" not in output
    result = json.loads(output.splitlines()[-1])
    assert result["errors"] == [f"search_2 {case.query} invalid response"]
    assert result["timings"]["search_2"] == {"n": 0, "p50_ms": None, "p95_ms": None}
