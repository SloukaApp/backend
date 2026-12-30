from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid7

import pytest

from src.core.uow import UnitOfWork
from src.importer.catalog import pinned_manifest
from src.importer.pipeline import release
from src.importer.pipeline.compile import _ordered
from src.modules.dictionaries.dto import Article, ReleaseInfo, ReleaseInput, WordInput
from src.modules.dictionaries.errors import InvalidReleaseError
from src.modules.dictionaries.service import DictionaryService
from src.modules.search.dto import WordPage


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


async def test_ensure_checks_an_active_release_without_fetching_or_writing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uow, service, head = _import(monkeypatch)
    ready = head.model_copy(update={"state": "ready"})
    service.active_id.return_value = ready.id
    service.find_ready.return_value = ready
    monkeypatch.setattr(release, "fetch", lambda _root: pytest.fail("unexpected download"))
    probe = AsyncMock()
    monkeypatch.setattr(release, "check_lookup", probe)

    assert await release.ensure(uow, service) == ready
    service.find_ready.assert_awaited_once_with(pinned_manifest())
    probe.assert_awaited_once_with(uow, ready.id)
    service.begin.assert_not_awaited()
    service.activate.assert_not_awaited()


async def test_ensure_rejects_a_broken_download_before_starting_a_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uow, service, _ = _import(monkeypatch)
    service.active_id.return_value = uuid7()
    service.find_ready.return_value = None
    paths: list[Path] = []

    def failed_fetch(root: Path) -> None:
        paths.append(root)
        (root / "partial").write_bytes(b"partial")
        raise ValueError("Checksum mismatch")

    monkeypatch.setattr(release, "fetch", failed_fetch)
    with pytest.raises(ValueError, match="Checksum mismatch"):
        await release.ensure(uow, service)
    assert not paths[0].exists()
    service.begin.assert_not_awaited()
    service.activate.assert_not_awaited()


async def test_completion_records_the_final_partial_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    uow, service, head = _import(monkeypatch)

    def words(_root: Path) -> Generator[WordInput]:
        for i in range(502):
            yield WordInput(identity=str(i), lemma="тэст")

    monkeypatch.setattr(release, "compile_words", words)
    await release.build(tmp_path, uow, service)
    assert [len(call.args[1]) for call in service.append.await_args_list] == [500, 2]
    service.finish.assert_awaited_once_with(head.id, expected_words=502)
    service.activate.assert_not_awaited()


async def test_bad_preview_keeps_previous_release(monkeypatch: pytest.MonkeyPatch) -> None:
    uow, service, head = _import(monkeypatch)
    preview = AsyncMock(spec=release.ReleasePreviewService)
    preview.lookup.return_value = WordPage(
        query="сабакамі", items=[], total=0, limit=20, offset=0, suggestions=[]
    )
    monkeypatch.setattr(release, "ReleasePreviewService", lambda *_args: preview)
    with pytest.raises(InvalidReleaseError, match="form ranking"):
        await release.publish(uow, service, head.id, uuid7())
    service.activate.assert_not_awaited()
