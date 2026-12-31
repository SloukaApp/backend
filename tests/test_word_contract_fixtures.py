import json
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid7

import pytest
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.dictionaries.grammar import grammar_features
from src.modules.search.external import VerbumArticle, VerbumPagination, VerbumResponse
from src.modules.search.schemas import TranslateResponse, WordDetailResponse, WordPageResponse
from src.modules.search.verbum import VerbumClient
from tests.test_search_http import RedisDouble, dictionary_api_context, dictionary_settings

FIXTURES = Path(__file__).parent / "fixtures" / "words"


def _example[T: BaseModel](name: str, schema: type[T]) -> T:
    raw = (FIXTURES / name).read_bytes()
    result = schema.model_validate_json(raw, strict=True)
    assert result.model_dump(mode="json") == json.loads(raw)
    return result


def test_lookup_links_homonyms_and_readings_to_details() -> None:
    page = _example("lookup.json", WordPageResponse)
    detail = _example("detail.json", WordDetailResponse)
    morphology = _example("detail_morphology.json", WordDetailResponse)

    assert (page.query, page.limit, page.offset) == ("каса", 20, 0)
    first, second, third = page.items
    assert page.total == len({item.id for item in page.items}) == 3
    assert first.lemma == second.lemma
    assert (first.homonym, second.homonym) == ("I", "II")
    for item, word in ((second, detail), (third, morphology)):
        assert (item.id, item.lemma, item.homonym) == (word.id, word.lemma, word.homonym)
        assert item.part_of_speech == word.part_of_speech
        lemma, reading = item.matches
        assert (lemma.kind, lemma.spelling) == ("lemma", word.lemma)
        (form,) = word.forms
        assert (reading.kind, reading.spelling, reading.tag) == ("form", form.spelling, form.tag)
        (grammar,) = [s for s in word.sources if s.source == "grammardb"]
        assert form.locator == grammar.locator
        assert grammar.tag is not None
        assert grammar.features == grammar_features(grammar.tag)
        assert reading.features == form.features == grammar_features(grammar.tag, form.tag)

    (sense,) = detail.senses
    assert second.preview == sense.definitions[0].text
    sources = {(s.source, s.locator) for s in detail.sources}
    assert len({d.source for d in sense.definitions}) == 2
    assert all((d.source, d.locator) in sources for d in sense.definitions)
    linked, ambiguous = detail.synonyms[0].members
    assert linked.word_id is not None
    assert ambiguous.spelling == detail.lemma
    assert ambiguous.word_id is None
    assert third.preview is None
    assert [s.source for s in morphology.sources] == ["grammardb"]
    assert morphology.senses == []


async def test_empty_lookup_response(monkeypatch: pytest.MonkeyPatch) -> None:
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = uuid7()
    session.execute.return_value = []
    session.scalars.return_value = ["сне́жань", "сне́жны"]
    async with dictionary_api_context(
        monkeypatch, dictionary_settings(), RedisDouble(), lambda: session
    ) as (api, upstream, _):
        response = await api.get("/api/v1/words", params={"query": "снеж"})
        assert not upstream.calls
    assert response.status_code == 200
    expected = _example("lookup_empty.json", WordPageResponse)
    assert response.json() == expected.model_dump(mode="json")


async def test_translation_response(monkeypatch: pytest.MonkeyPatch) -> None:
    article = VerbumArticle(
        ID="example-1",
        DictionaryID="rbs10",
        Content=(
            '<p><b class="hw">коса́</b><sup>II</sup> <i>ж.</i> <b>1.</b> каса́</p>'
            '<p class="ms-3"><b>острая коса</b> — вострая каса</p>'
        ),
    )
    upstream = VerbumResponse(
        DictIDs=["rbs10"],
        Q="коса",
        Prefix="",
        Articles=[article],
        TermSuggestions=[],
        Pagination=VerbumPagination(Current=1, Total=1, Relation="eq"),
    )
    monkeypatch.setattr(VerbumClient, "search", AsyncMock(return_value=upstream))
    settings = dictionary_settings()
    async with dictionary_api_context(monkeypatch, settings, RedisDouble()) as (api, _, _):
        response = await api.get("/api/v1/translate", params={"query": "коса", "page": 1})
    assert response.status_code == 200
    expected = _example("translate.json", TranslateResponse)
    assert response.json() == expected.model_dump(mode="json")
