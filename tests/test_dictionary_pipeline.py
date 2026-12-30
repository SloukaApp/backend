from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid7

import pytest

from src.core.uow import UnitOfWork
from src.importer.pipeline import release
from src.importer.pipeline.compile import _ordered
from src.modules.dictionaries.dto import Article, ReleaseInfo, ReleaseInput, WordInput
from src.modules.dictionaries.service import DictionaryService


def test_external_merge_preserves_duplicate_keys_across_chunks(tmp_path: Path) -> None:
    entries = (
        Article(source="tsbm", lemma=lemma, locator=str(i))
        for i, lemma in enumerate(("вясна́", "яма", "А", "я́ма", "а", "вясна"))
    )
    ordered = _ordered(entries, Article, tmp_path, chunk_size=2)
    assert [a.locator for a in ordered] == ["2", "4", "0", "5", "1", "3"]


def _import(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, AsyncMock, ReleaseInfo]:
    uow = MagicMock(spec=UnitOfWork)
    service = AsyncMock(spec=DictionaryService)
    head = ReleaseInfo(id=uuid7(), state="building", word_count=0, form_count=0)
    service.begin.return_value = head
    monkeypatch.setattr(
        release, "manifest", lambda _root: ReleaseInput(compiler_version="test", sources=())
    )
    return uow, service, head


async def test_interrupted_stream_does_not_publish_partial_batches(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    uow, service, head = _import(monkeypatch)

    def broken(_root: Path) -> Generator[WordInput]:
        for i in range(501):
            yield WordInput(identity=str(i), lemma="тэст")
        raise ValueError("source failure")

    monkeypatch.setattr(release, "compile_words", broken)
    with pytest.raises(ValueError, match="source failure"):
        await release.build(tmp_path, uow, service)
    service.append.assert_awaited_once()
    service.fail.assert_awaited_once_with(head.id)
    service.finish.assert_not_awaited()
    service.activate.assert_not_awaited()


async def test_repeat_build_skips_parsing_and_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    uow, service, head = _import(monkeypatch)
    service.begin.return_value = head.model_copy(update={"state": "ready"})
    assert (await release.build(tmp_path, uow, service)).id == head.id
    service.append.assert_not_awaited()
    service.activate.assert_not_awaited()
