import asyncio
import hashlib
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid7

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src import main
from src.core.config import RedisConfig, Settings, get_settings
from src.core.db import build_engine, build_session_factory
from src.core.uow import UnitOfWork
from src.importer import catalog
from src.importer.pipeline import release
from src.modules.auth.dependencies import get_confirmed_user
from src.modules.dictionaries import models
from src.modules.dictionaries.dto import (
    Article,
    Definition,
    Example,
    Form,
    Paradigm,
    ReleaseInfo,
    ReleaseInput,
    SourceInput,
    Synonym,
    WordInput,
)
from src.modules.dictionaries.errors import InvalidReleaseError
from src.modules.dictionaries.service import DictionaryService


def _source(code: str, count: int = 1, version: str = "v1") -> SourceInput:
    return SourceInput(
        code=code,
        version=version,
        checksum=f"{code}-{version}",
        attribution=f"Test {code}",
        record_count=count,
    )


@dataclass
class Writer:
    sessions: async_sessionmaker[AsyncSession]
    prefix: str
    initial: UUID | None

    def service(self) -> DictionaryService:
        return DictionaryService(UnitOfWork(self.sessions))

    def manifest(self, *sources: SourceInput) -> ReleaseInput:
        return ReleaseInput(compiler_version=self.prefix, sources=sources)

    def word(self, locator: str, lemma: str) -> WordInput:
        return WordInput(
            identity=self.prefix + locator,
            lemma=lemma,
            articles=(Article(source="tsbm", locator=locator, lemma=lemma),),
        )

    async def ready(self, version: str, *words: WordInput) -> ReleaseInfo:
        service = self.service()
        async with service.uow:
            build = await service.begin(self.manifest(_source("tsbm", len(words), version)))
        async with service.uow:
            await service.append(build.id, words)
        async with service.uow:
            return await service.finish(build.id, expected_words=len(words))


@pytest.fixture
async def writer(decks_settings: Settings) -> AsyncIterator[Writer]:
    engine = build_engine(decks_settings.db)
    sessions = build_session_factory(engine)
    async with sessions() as session:
        initial = await session.scalar(select(models.ActiveRelease.release_id))
    prefix = f"dictionary-test-{uuid7()}"
    try:
        yield Writer(sessions, prefix, initial)
    finally:
        async with sessions.begin() as session:
            ids = select(models.Release.id).where(
                models.Release.compiler_version.startswith(prefix)
            )
            await session.execute(
                update(models.ActiveRelease)
                .where(models.ActiveRelease.release_id.in_(ids))
                .values(release_id=initial)
            )
            for model in (
                models.DefinitionPart,
                models.Definition,
                models.Sense,
                models.ArticlePart,
                models.SynonymMember,
                models.Spelling,
                models.WordForm,
                models.SourceRecord,
                models.WordVersion,
                models.ReleaseSource,
            ):
                await session.execute(delete(model).where(model.release_id.in_(ids)))
            await session.execute(delete(models.Release).where(models.Release.id.in_(ids)))
            await session.execute(
                delete(models.Word).where(models.Word.identity.startswith(prefix))
            )
        await engine.dispose()


async def test_grouped_facts_and_shared_morphology(writer: Writer) -> None:
    service = writer.service()
    sources = (_source("grammardb"), _source("tsbm"), _source("tsblm2022"), _source("klyshka"))
    async with service.uow:
        build = await service.begin(writer.manifest(*sources))
    paradigm = Paradigm(
        locator="1019133",
        lemma="каса́",
        tag="N",
        part_of_speech="NOUN",
        forms=(Form(spelling="ко́сы", tag="NP", variant="a", kind="rare"),),
    )
    word = WordInput(
        identity=writer.prefix + "1",
        lemma="каса́",
        homonym="1",
        part_of_speech="NOUN",
        paradigms=(paradigm,),
        articles=(
            Article(
                source="tsbm",
                locator="42",
                lemma="касі́ца",
                spellings=("ка́ска",),
                grammar="ж.",
                homonym="I",
                part_of_speech="NOUN",
                labels=("разм.",),
                phrases=("Плесці касу́.",),
                related=("касі́чка",),
                definitions=(
                    Definition(
                        text="Сплеценыя валасы.",
                        number="1",
                        labels=("перан.",),
                        examples=(Example(text="Доўгая каса́.", citation="А."),),
                        notes=("Заўвага.",),
                    ),
                    Definition(text="Гл. пляцёнка.", reference="пляцёнка", reference_number="2"),
                ),
            ),
            Article(
                source="tsblm2022",
                locator="42",
                lemma="каса́",
                definitions=(Definition(text="Заплеценыя пасмы."),),
            ),
            Article(
                source="klyshka",
                locator="1",
                lemma="каса́",
                synonyms=(
                    (Synonym(spelling="касі́ца", label="разм."), Synonym(spelling="пляцёнка")),
                    (Synonym(spelling="пасма"),),
                ),
            ),
        ),
        sense_indices=((1, 2), (1,), ()),
    )
    homonym = WordInput(
        identity=writer.prefix + "2", lemma="каса́", homonym="2", paradigms=(paradigm,)
    )
    async with service.uow:
        await service.append(build.id, (word,))
    # Every source locator is present already. A stopped compiler must still
    # leave the release unpublished until the second homonym is emitted.
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.validate(build.id)
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.finish(build.id, expected_words=2)
    async with service.uow:
        await service.append(build.id, (homonym,))
    async with service.uow:
        ready = await service.finish(build.id, expected_words=2)
    async with service.uow:
        assert await service.validate(build.id) == ready
    assert ready == ReleaseInfo(id=build.id, state="ready", word_count=2, form_count=2)
    async with service.uow:
        assert await service.begin(writer.manifest(*reversed(sources))) == ready
        assert await service.active_id() == writer.initial

    async with writer.sessions() as session:
        versions = (
            await session.scalars(
                select(models.WordVersion)
                .where(models.WordVersion.release_id == build.id)
                .order_by(models.WordVersion.homonym)
            )
        ).all()
        first, second = versions
        assert first.word_id != second.word_id
        assert (first.key, first.lemma, first.preview) == ("каса", "каса́", "Сплеценыя валасы.")
        assert second.preview is None
        forms = (
            await session.scalars(select(models.WordForm).filter_by(release_id=build.id))
        ).all()
        assert {f.word_id for f in forms} == {first.word_id, second.word_id}
        assert {(f.spelling, f.key, f.tag, f.variant, f.kind) for f in forms} == {
            ("ко́сы", "косы", "NP", "a", "rare")
        }
        record = (
            await session.scalars(
                select(models.SourceRecord).filter_by(release_id=build.id, source="tsbm")
            )
        ).one()
        assert (record.locator, record.lemma, record.grammar, record.homonym) == (
            "42",
            "касі́ца",
            "ж.",
            "I",
        )
        spellings = await session.scalars(
            select(models.Spelling)
            .filter_by(release_id=build.id)
            .order_by(models.Spelling.position)
        )
        assert [(s.spelling, s.key) for s in spellings] == [
            ("ка́ска", "каска"),
            ("касі́ца", "касіца"),
        ]
        definitions = (
            await session.scalars(
                select(models.Definition)
                .filter_by(release_id=build.id)
                .order_by(models.Definition.record_no, models.Definition.position)
            )
        ).all()
        assert [(d.sense_no, d.number, d.text) for d in definitions] == [
            (1, "1", "Сплеценыя валасы."),
            (2, None, "Гл. пляцёнка."),
            (1, None, "Заплеценыя пасмы."),
        ]
        assert (definitions[1].reference, definitions[1].reference_number) == ("пляцёнка", "2")
        details = await session.scalars(
            select(models.DefinitionPart)
            .filter_by(release_id=build.id)
            .order_by(models.DefinitionPart.part_no)
        )
        assert [(d.kind, d.text, d.citation) for d in details] == [
            ("label", "перан.", None),
            ("example", "Доўгая каса́.", "А."),
            ("note", "Заўвага.", None),
        ]
        parts = await session.scalars(
            select(models.ArticlePart)
            .filter_by(release_id=build.id)
            .order_by(models.ArticlePart.position)
        )
        assert [(p.kind, p.text) for p in parts] == [
            ("label", "разм."),
            ("phrase", "Плесці касу́."),
            ("related", "касі́чка"),
        ]
        synonyms = await session.scalars(
            select(models.SynonymMember)
            .filter_by(release_id=build.id)
            .order_by(models.SynonymMember.group_no, models.SynonymMember.position)
        )
        assert [(s.group_no, s.spelling, s.key, s.label) for s in synonyms] == [
            (1, "касі́ца", "касіца", "разм."),
            (1, "пляцёнка", "пляцёнка", None),
            (2, "пасма", "пасма", None),
        ]


async def test_ensure_builds_once_and_reuses_verified_releases_across_deploys(
    writer: Writer, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = writer.service()
    asset = catalog.Asset("test", hashlib.sha256(b"test").hexdigest(), "https://example.org/test")
    source = catalog.Source("tsbm", "1", "test", 1, asset)
    monkeypatch.setattr(catalog, "SOURCES", (source,))
    monkeypatch.setattr(catalog, "COMPILER_VERSION", writer.prefix)
    downloads: list[Path] = []

    def download(root: Path) -> None:
        downloads.append(root)
        (root / asset.name).write_bytes(b"test")

    def words(_root: Path) -> Iterator[WordInput]:
        yield writer.word("1", "зіма́")

    monkeypatch.setattr(release, "fetch", download)
    monkeypatch.setattr(release, "compile_words", words)
    probe = AsyncMock()
    monkeypatch.setattr(release, "check_lookup", probe)
    first = await release.ensure(service.uow, service)
    assert first.state == "ready"
    assert len(downloads) == 1
    assert not downloads[0].exists()
    async with service.uow:
        assert await service.active_id() == first.id

    monkeypatch.setattr(catalog, "COMPILER_VERSION", writer.prefix + "-new-model")
    probe.side_effect = InvalidReleaseError("probe failed")
    with pytest.raises(InvalidReleaseError, match="probe failed"):
        await release.ensure(service.uow, service)
    async with service.uow:
        assert await service.active_id() == first.id
        second = await service.find_ready(catalog.pinned_manifest())
    assert second is not None
    assert second.id != first.id
    assert len(downloads) == 2

    probe.side_effect = None
    assert await release.ensure(service.uow, service) == second
    async with service.uow:
        assert await service.active_id() == second.id
    monkeypatch.setattr(catalog, "COMPILER_VERSION", writer.prefix)
    assert await release.ensure(service.uow, service) == first
    async with service.uow:
        assert await service.active_id() == first.id
    assert len(downloads) == 2


async def test_interruption_correction_deletion_and_rollback(writer: Writer) -> None:
    service = writer.service()
    old = await writer.ready("1", writer.word("a", "весна́"), writer.word("b", "зіма́"))
    async with service.uow:
        await service.activate(old.id, expected=writer.initial)

    manifest = writer.manifest(_source("tsbm", 2, "interrupted"))
    async with service.uow:
        partial = await service.begin(manifest)
    async with service.uow:
        await service.append(partial.id, (writer.word("a", "вясна́"),))
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.finish(partial.id, expected_words=1)
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.activate(partial.id, expected=old.id)
    async with service.uow:
        retry = await service.begin(manifest)
    assert retry.id != partial.id
    assert (retry.state, retry.word_count) == ("building", 0)
    async with service.uow:
        await service.fail(retry.id)
    async with service.uow:
        assert (await service.info(retry.id)).state == "failed"
        assert await service.active_id() == old.id
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.activate(retry.id, expected=old.id)

    new = await writer.ready("2", writer.word("a", "вясна́"))
    async with service.uow:
        await service.activate(new.id, expected=old.id)
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.activate(old.id, expected=old.id)
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.append(old.id, (writer.word("c", "ле́та"),))
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.fail(new.id)
    async with service.uow:
        assert await service.active_id() == new.id

    async with writer.sessions() as session:
        rows = await session.scalars(
            select(models.WordVersion).where(models.WordVersion.release_id.in_((old.id, new.id)))
        )
        versions = {(r.release_id, r.lemma): r.word_id for r in rows}
        assert set(versions) == {(old.id, "весна́"), (old.id, "зіма́"), (new.id, "вясна́")}
        assert versions[old.id, "весна́"] == versions[new.id, "вясна́"]
    async with service.uow:
        await service.activate(old.id, expected=new.id)
    async with service.uow:
        assert await service.active_id() == old.id
        assert await service.info(old.id) == old


async def test_only_one_concurrent_publisher_can_replace_a_predecessor(writer: Writer) -> None:
    first = await writer.ready("1", writer.word("a", "зіма́"))
    second = await writer.ready("2", writer.word("b", "ле́та"))

    async def publish(target: UUID) -> UUID | None:
        service = writer.service()
        try:
            async with service.uow:
                await service.activate(target, expected=writer.initial)
        except InvalidReleaseError:
            return None
        return target

    results = await asyncio.gather(publish(first.id), publish(second.id))
    assert results.count(None) == 1
    service = writer.service()
    async with service.uow:
        assert await service.active_id() in {r for r in results if r is not None}


async def test_duplicate_records_and_competing_builds(writer: Writer) -> None:
    service = writer.service()
    data = writer.manifest(_source("tsbm"))
    async with service.uow:
        build = await service.begin(data)
    async with service.uow:
        competitor = await service.begin(data)
    word = writer.word("a", "зіма́")
    async with service.uow:
        await service.append(build.id, (word,))
    for duplicate in (word, word.model_copy(update={"identity": writer.prefix + "b"})):
        with pytest.raises(InvalidReleaseError):
            async with service.uow:
                await service.append(build.id, (duplicate,))
    async with service.uow:
        ready = await service.finish(build.id, expected_words=1)
    async with service.uow:
        await service.append(competitor.id, (word,))
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.finish(competitor.id, expected_words=1)
    async with service.uow:
        assert await service.begin(data) == ready
    async with service.uow:
        changed = await service.begin(
            data.model_copy(update={"compiler_version": writer.prefix + "2"})
        )
        assert changed.id != ready.id


async def test_bad_facts_and_missing_sources_are_rejected(writer: Writer) -> None:
    service = writer.service()
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.begin(writer.manifest(_source("tsbm"), _source("tsbm")))
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.info(uuid7())
    async with service.uow:
        build = await service.begin(writer.manifest(_source("tsbm"), _source("klyshka")))
    word = writer.word("a", "зіма́")
    article = word.articles[0]
    defined = article.model_copy(update={"definitions": (Definition(text="Пара года."),)})
    for invalid in (
        word.model_copy(update={"articles": ()}),
        word.model_copy(update={"lemma": " "}),
        word.model_copy(update={"articles": (article.model_copy(update={"source": "other"}),)}),
        word.model_copy(update={"articles": (defined,)}),
        word.model_copy(update={"articles": (defined,), "sense_indices": ((0,),)}),
    ):
        with pytest.raises(InvalidReleaseError):
            async with service.uow:
                await service.append(build.id, (invalid,))
    async with service.uow:
        await service.append(build.id, (word, writer.word("b", "ле́та")))
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.finish(build.id, expected_words=2)


async def test_missing_persisted_forms_prevent_publication(writer: Writer) -> None:
    service = writer.service()
    async with service.uow:
        build = await service.begin(writer.manifest(_source("grammardb")))
    paradigm = Paradigm(
        locator="a",
        lemma="зіма́",
        part_of_speech="NOUN",
        tag="N",
        forms=(Form(spelling="зімо́й", tag="IS"), Form(spelling="зімы́", tag="GS")),
    )
    word = WordInput(identity=writer.prefix, lemma="зіма́", paradigms=(paradigm,))

    async def interrupt() -> None:
        async with service.uow:
            await service.append(build.id, (word,))
            raise RuntimeError("Interrupted batch")

    with pytest.raises(RuntimeError, match="Interrupted batch"):
        await interrupt()
    async with service.uow:
        assert (await service.info(build.id)).form_count == 0
    async with service.uow:
        await service.append(build.id, (word,))
    async with writer.sessions.begin() as session:
        await session.execute(delete(models.WordForm).filter_by(release_id=build.id, position=2))
    with pytest.raises(InvalidReleaseError):
        async with service.uow:
            await service.finish(build.id, expected_words=1)
    async with service.uow:
        assert (await service.info(build.id)).state == "building"
        assert await service.active_id() == writer.initial


async def test_http_cache_follows_activation_and_rollback(
    writer: Writer,
    decks_settings: Settings,
    redis_test_server: tuple[Redis, RedisConfig],
) -> None:
    redis, config = redis_test_server
    decks_settings.redis = config
    app = main.create_app()
    app.state.session_factory = writer.sessions
    app.state.redis = redis
    app.dependency_overrides[get_settings] = lambda: decks_settings
    account = SimpleNamespace(id=uuid7())
    app.dependency_overrides[get_confirmed_user] = lambda: account

    async def publish(version: str, text: str) -> ReleaseInfo:
        article = Article(
            source="tsbm", locator="one", lemma="сло́ва", definitions=(Definition(text=text),)
        )
        word = WordInput(
            identity=writer.prefix + "one",
            lemma=article.lemma,
            articles=(article,),
            sense_indices=((1,),),
        )
        return await writer.ready(version, word)

    first = await publish("first", "Пачатковае.")
    second = await publish("second", "Удакладненае.")
    service = writer.service()
    expected = writer.initial
    word_id = None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1/"
    ) as client:
        for release, text in (
            (first, "Пачатковае."),
            (second, "Удакладненае."),
            (first, "Пачатковае."),
        ):
            async with service.uow:
                await service.activate(release.id, expected)
            expected = release.id
            results = (
                (await client.get("words", params={"query": "СЛОВА"})).raise_for_status().json()
            )
            assert results["total"] == 1
            item = results["items"][0]
            assert item["preview"] == text
            word_id = word_id or item["id"]
            assert word_id == item["id"]
            detail = (await client.get(f"words/{word_id}")).raise_for_status().json()
            assert detail["senses"][0]["definitions"][0]["text"] == text
