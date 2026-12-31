"""Integration tests against the migrated PostgreSQL schema, using synthetic records."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from os import getenv
from uuid import UUID, uuid7

import pytest
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import PostgresConfig
from src.core.db import build_engine, build_session_factory
from src.modules.dictionaries.grammar import grammar_features
from src.modules.dictionaries.models import (
    ActiveRelease,
    ArticlePart,
    Definition,
    DefinitionPart,
    Release,
    ReleaseSource,
    Sense,
    SourceRecord,
    Spelling,
    SynonymMember,
    Word,
    WordForm,
    WordVersion,
)
from src.modules.dictionaries.normalization import lookup_key
from src.modules.search import repository
from src.modules.search.dto import DefinitionExample, WordQuery

_NOUN = "NCAINM1"


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    dsn = getenv("TEST_DATABASE_DSN")
    if not dsn:
        pytest.skip("TEST_DATABASE_DSN must point to a migrated test PostgreSQL database")
    engine = build_engine(PostgresConfig.model_validate({"dsn": dsn}))
    try:
        async with build_session_factory(engine)() as session:
            yield session
    finally:
        await engine.dispose()


async def _release(session: AsyncSession, state: str = "ready") -> UUID:
    release_id = uuid7()
    session.add(
        Release(
            id=release_id,
            fingerprint=str(release_id),
            compiler_version="test",
            state=state,
            created_at=datetime.now(UTC),
        )
    )
    await session.flush()
    session.add_all(
        ReleaseSource(
            release_id=release_id,
            code=code,
            version=f"{code}-v1",
            checksum="test",
            attribution=f"Credit {code}",
        )
        for code in ("grammardb", "tsbm", "tsblm2022", "klyshka")
    )
    await session.flush()
    return release_id


async def _word(
    session: AsyncSession,
    release_id: UUID,
    lemma: str,
    *,
    word_id: UUID | None = None,
    homonym: str | None = None,
    preview: str | None = None,
    source: str = "grammardb",
    pos: str = "NOUN",
    tag: str = _NOUN,
) -> UUID:
    if word_id is None:
        word_id = uuid7()
        session.add(Word(id=word_id, identity=str(word_id)))
        await session.flush()
    session.add(
        WordVersion(
            release_id=release_id,
            word_id=word_id,
            lemma=lemma,
            key=lookup_key(lemma),
            homonym=homonym,
            preview=preview,
            part_of_speech=pos,
        )
    )
    await session.flush()
    session.add(
        SourceRecord(
            release_id=release_id,
            word_id=word_id,
            record_no=1,
            source=source,
            locator=str(word_id),
            lemma=lemma,
            tag=tag if source == "grammardb" else None,
            homonym=homonym,
            part_of_speech=pos,
        )
    )
    await session.flush()
    if preview is not None:
        session.add(Sense(release_id=release_id, word_id=word_id, sense_no=1))
        await session.flush()
        session.add(
            Definition(
                release_id=release_id,
                word_id=word_id,
                record_no=1,
                position=1,
                sense_no=1,
                text=preview,
            )
        )
        await session.flush()
    return word_id


def _form(release_id: UUID, word_id: UUID, spelling: str, tag: str, position: int = 1) -> WordForm:
    return WordForm(
        release_id=release_id,
        word_id=word_id,
        record_no=1,
        position=position,
        spelling=spelling,
        key=lookup_key(spelling),
        tag=tag,
        variant="a",
        kind="standard",
    )


def _variant(release_id: UUID, word_id: UUID, spelling: str, position: int = 1) -> Spelling:
    return Spelling(
        release_id=release_id,
        word_id=word_id,
        record_no=1,
        position=position,
        spelling=spelling,
        key=lookup_key(spelling),
    )


async def test_active_release_and_pinned_reads(session: AsyncSession) -> None:
    active = update(ActiveRelease)
    await session.execute(active.values(release_id=None))
    assert await repository.active_release_id(session) is None
    for state in ("building", "failed"):
        unpublished = await _release(session, state)
        await session.execute(active.values(release_id=unpublished))
        assert await repository.active_release_id(session) is None

    old = await _release(session)
    word = await _word(session, old, "сло́ва")
    session.add(_form(old, word, "сло́вам", "IS"))
    await session.execute(active.values(release_id=old))
    pinned = await repository.active_release_id(session)
    assert pinned == old

    new = await _release(session)
    await _word(session, new, "но́вае", word_id=word)
    session.add(_variant(new, word, "сло́вечка"))
    await session.flush()
    await session.execute(active.values(release_id=new))
    assert await repository.active_release_id(session) == new
    query = WordQuery(query="словам")
    assert (await repository.lookup(session, pinned, query)).items[0].lemma == "сло́ва"
    assert (await repository.lookup(session, new, query)).total == 0
    assert (await repository.lookup(session, pinned, WordQuery(query="сло"))).suggestions == [
        "сло́ва"
    ]
    detail = await repository.detail(session, pinned, word)
    assert detail is not None
    assert detail.lemma == "сло́ва"
    assert detail.spellings == []
    assert len(detail.forms) == 1
    assert await repository.detail(session, pinned, uuid7()) is None


async def test_rank_all_words_before_pagination_and_keep_readings(session: AsyncSession) -> None:
    release = await _release(session)
    for i in range(21):
        other = await _word(session, release, f"форма {i:02}")
        session.add(_form(release, other, "сло́ва", "GS"))
    variant = await _word(session, release, "варыя́нт")
    session.add(_variant(release, variant, "сло́ва"))
    direct = await _word(session, release, "сло́ва")
    session.add_all(
        [
            _form(release, direct, "сло́ва", "NS"),
            _form(release, direct, "сло́ва", "AS", 2),
            _form(release, direct, "сло́ва", "NS", 3),
        ]
    )
    await _word(session, release, "сло́ўнік", source="tsbm", preview="сло́ва")
    await _word(session, release, "сло́вечка")
    await session.flush()

    for query in ("слова", "СЛОВА", "сло́ва"):
        first = await repository.lookup(session, release, WordQuery(query=query, limit=2))
        assert first.query == query.lower()
        assert first.total == 23
        assert first.suggestions == []
        assert [item.id for item in first.items] == [direct, variant]
        assert [item.matches[0].kind for item in first.items] == ["lemma", "variant"]
        assert [(m.kind, m.tag) for m in first.items[0].matches] == [
            ("lemma", None),
            ("form", "AS"),
            ("form", "NS"),
        ]
    full = await repository.lookup(session, release, WordQuery(query="слова", limit=100))
    pages = [
        await repository.lookup(session, release, WordQuery(query="слова", offset=n, limit=7))
        for n in range(0, 29, 7)
    ]
    assert all(page.total == full.total and page.limit == 7 for page in pages)
    assert [item for page in pages for item in page.items] == full.items
    assert len({item.id for item in full.items}) == 23
    assert pages[-1].offset == 28
    assert pages[-1].items == []
    assert pages[-1].suggestions == []


async def test_stress_and_definition_break_ties_without_hiding_homonyms(
    session: AsyncSession,
) -> None:
    release = await _release(session)
    bare = await _word(session, release, "му́ка", homonym="I")
    defined = await _word(session, release, "мука́", homonym="II", source="tsbm", preview="тэкст")
    noun = await _word(session, release, "ма́ра")
    verb = await _word(session, release, "мары́ць", pos="VERB", tag="VIMN2")
    session.add_all(
        [
            _form(release, noun, "ма́ры", "GS"),
            _form(release, noun, "ма́ры", "NP", 2),
            _form(release, verb, "мары́", "I2S"),
        ]
    )
    await session.flush()
    unaccented = await repository.lookup(session, release, WordQuery(query="мука"))
    assert [(w.id, w.homonym, w.preview) for w in unaccented.items] == [
        (defined, "II", "тэкст"),
        (bare, "I", None),
    ]
    accented = await repository.lookup(session, release, WordQuery(query="му́ка"))
    assert [w.id for w in accented.items] == [bare, defined]
    ambiguous = await repository.lookup(session, release, WordQuery(query="мары"))
    assert {w.id: len(w.matches) for w in ambiguous.items} == {noun: 2, verb: 1}
    stressed = await repository.lookup(session, release, WordQuery(query="мары́"))
    assert [w.id for w in stressed.items] == [verb, noun]
    assert stressed.items[0].part_of_speech == "VERB"
    assert stressed.items[0].matches[0].features["mood"] == "imperative"


async def test_phrases_and_literal_prefix_suggestions(session: AsyncSession) -> None:
    release = await _release(session)
    word = await _word(session, release, "аб’е́кт у сло́ве")
    session.add(_variant(release, word, "аб’е́кт"))
    for value in ("сло́ва", "сло́ва", "сло́вам", "сло́ўнік", "100%а", "100_б", "100/в"):
        await _word(session, release, value)
    for i in reversed(range(8)):
        await _word(session, release, f"прыклад {i}")
    phrase = await repository.lookup(session, release, WordQuery(query="АБ'ЕКТ   У СЛОВЕ"))
    assert [w.id for w in phrase.items] == [word]
    for query, expected in [
        ("сло", ["сло́ва", "сло́вам", "сло́ўнік"]),
        ("аб'е", ["аб’е́кт", "аб’е́кт у сло́ве"]),
        ("пры", [f"прыклад {i}" for i in range(5)]),
        ("100%", ["100%а"]),
        ("100_", ["100_б"]),
        ("100/", ["100/в"]),
        ("%", []),
        ("_", []),
        ("\u0301", []),
        ("няма", []),
        ("слоу", []),
    ]:
        result = await repository.lookup(session, release, WordQuery(query=query))
        assert result.total == 0
        assert result.items == []
        assert result.suggestions == expected


async def test_full_detail_and_form_match_keep_source_provenance(session: AsyncSession) -> None:
    release = await _release(session)
    word = await _word(session, release, "саба́ка")
    session.add_all(
        [
            _form(release, word, "саба́камі", "IP", 2),
            _form(release, word, "саба́ку", "AS"),
            _variant(release, word, "саба́чка"),
            _variant(release, word, "саба́чка", 2),
        ]
    )
    for number, code in [(3, "tsblm2022"), (2, "tsbm")]:
        session.add(
            SourceRecord(
                release_id=release,
                word_id=word,
                record_no=number,
                source=code,
                locator="42",
                lemma="САБА́КА",
                grammar="м.",
                part_of_speech="NOUN",
                homonym="I",
            )
        )
    session.add_all(Sense(release_id=release, word_id=word, sense_no=n) for n in (2, 1))
    await session.flush()
    for position, kind in enumerate(("label", "phrase", "related")):
        session.add(
            ArticlePart(
                release_id=release,
                word_id=word,
                record_no=2,
                position=position,
                kind=kind,
                text=f"article {kind}",
            )
        )
    for record, sense in [(3, 1), (2, 2), (2, 1)]:
        session.add(
            Definition(
                release_id=release,
                word_id=word,
                record_no=record,
                position=sense,
                sense_no=sense,
                number=f"{sense}а",
                text=f"{record}-{sense}",
                reference="спасылка",
                reference_number="II",
            )
        )
    await session.flush()
    for number, kind in [(3, "example"), (2, "label"), (1, "example"), (4, "note")]:
        session.add(
            DefinitionPart(
                release_id=release,
                word_id=word,
                record_no=2,
                position=1,
                part_no=number,
                kind=kind,
                text=f"part {number}",
                citation="Аўтар" if number == 1 else None,
            )
        )
    await session.flush()

    page = await repository.lookup(session, release, WordQuery(query="сабакамі"))
    assert [item.lemma for item in page.items] == ["саба́ка"]
    (reading,) = page.items[0].matches
    assert (reading.kind, reading.spelling, reading.tag) == ("form", "саба́камі", "IP")
    assert reading.features["case"] == "instrumental"
    assert reading.features["number"] == "plural"

    detail = await repository.detail(session, release, word)
    assert detail is not None
    assert detail.spellings == ["саба́чка"]
    assert [s.source for s in detail.sources] == ["grammardb", "tsbm", "tsblm2022"]
    grammar, tsbm, other = detail.sources
    assert grammar.features == grammar_features(_NOUN)
    assert (tsbm.version, tsbm.attribution, tsbm.locator) == ("tsbm-v1", "Credit tsbm", "42")
    assert (tsbm.lemma, tsbm.homonym, tsbm.grammar) == ("САБА́КА", "I", "м.")
    assert tsbm.labels == ["article label"]
    assert tsbm.phrases == ["article phrase"]
    assert tsbm.related == ["article related"]
    assert other.labels == []
    assert [form.spelling for form in detail.forms] == ["саба́ку", "саба́камі"]
    form = detail.forms[1]
    assert (form.tag, form.variant, form.kind, form.locator) == ("IP", "a", "standard", str(word))
    assert form.features == reading.features
    assert [sense.number for sense in detail.senses] == [1, 2]
    assert [[d.text for d in s.definitions] for s in detail.senses] == [["2-1", "3-1"], ["2-2"]]
    entry, second = detail.senses[0].definitions
    assert (entry.source, entry.locator, entry.number) == ("tsbm", "42", "1а")
    assert (entry.reference, entry.reference_number) == ("спасылка", "II")
    assert entry.labels == ["part 2"]
    assert entry.notes == ["part 4"]
    assert entry.examples == [
        DefinitionExample(text="part 1", citation="Аўтар"),
        DefinitionExample(text="part 3", citation=None),
    ]
    assert second.source == "tsblm2022"
    assert second.examples == []
    assert detail.synonyms == []


def _synonym_groups(
    session: AsyncSession, release: UUID, head: UUID, groups: list[list[str]]
) -> None:
    for group, spellings in enumerate(groups):
        for position, spelling in enumerate(spellings):
            session.add(
                SynonymMember(
                    release_id=release,
                    word_id=head,
                    record_no=1,
                    group_no=group,
                    position=position,
                    spelling=spelling,
                    key=lookup_key(spelling),
                    label="разм." if position == 1 else None,
                )
            )


async def test_reverse_synonyms_keep_group_boundaries_and_uncertain_members(
    session: AsyncSession,
) -> None:
    release = await _release(session)
    head = await _word(session, release, "пу́ць", source="klyshka")
    target = await _word(session, release, "даро́га")
    session.add(_variant(release, target, "шлях"))
    session.add(_variant(release, target, "даро́га", 2))
    await _word(session, release, "ход", homonym="I")
    await _word(session, release, "ход", homonym="II")
    await _word(session, await _release(session), "шлях")
    groups = [
        ["пу́ць", "шлях", "ход", "няма"],
        ["пу́ць", "кіру́нак"],
        ["пу́ць", "даро́га"],
    ]
    _synonym_groups(session, release, head, groups)
    await session.flush()
    missing = await repository.lookup(session, release, WordQuery(query="няма"))
    assert [item.id for item in missing.items] == [head]
    assert missing.items[0].matches[0].kind == "synonym"
    assert missing.items[0].matches[0].spelling == "няма"
    exact = await repository.lookup(session, release, WordQuery(query="шлях"))
    assert [item.id for item in exact.items] == [target]
    forward = await repository.detail(session, release, head)
    assert forward is not None
    assert [[m.spelling for m in g.members] for g in forward.synonyms] == groups
    assert all((g.source, g.locator) == ("klyshka", str(head)) for g in forward.synonyms)

    other = await _word(session, release, "кіраваць")
    session.add(_form(release, other, "кірунак", "IP"))
    await session.flush()
    mixed = await repository.lookup(session, release, WordQuery(query="кіру́нак"))
    assert [item.id for item in mixed.items] == [other]
    assert mixed.total == 1
    assert mixed.suggestions == ["пу́ць"]

    queries: list[str] = []

    def capture(_conn: object, _cursor: object, statement: str, *args: object) -> None:
        queries.append(statement)

    event.listen(session.get_bind(), "before_cursor_execute", capture)
    reverse = await repository.detail(session, release, target)
    assert reverse is not None
    assert reverse.synonyms == [forward.synonyms[0], forward.synonyms[2]]
    members = reverse.synonyms[0].members
    assert [m.word_id for m in members] == [head, target, None, None]
    assert members[1].label == "разм."
    assert reverse.synonyms[1].members[1].word_id == target
    assert len(queries) <= 8
    assert all(query.startswith("SELECT") for query in queries)


async def test_numbered_synonym_groups_under_an_unmarked_head_keep_distinct_stress(
    session: AsyncSession,
) -> None:
    release = await _release(session)
    head = await _word(session, release, "галіна", source="klyshka")
    branch = await _word(session, release, "галі́на")
    field = await _word(session, release, "галіна́")
    name = await _word(session, release, "Галі́на")
    session.add(_variant(release, branch, "галіна"))
    groups = [["галі́на", "сук"], ["галі́на", "лапа"], ["галіна́", "участак", "ніва"]]
    _synonym_groups(session, release, head, groups)
    await session.flush()

    article = await repository.detail(session, release, head)
    assert article is not None
    assert [[m.spelling for m in g.members] for g in article.synonyms] == groups
    assert [g.members[0].word_id for g in article.synonyms] == [branch, branch, field]
    first = await repository.detail(session, release, branch)
    second = await repository.detail(session, release, field)
    assert first is not None
    assert second is not None
    assert first.synonyms == article.synonyms[:2]
    assert second.synonyms == article.synonyms[2:]
    person = await repository.detail(session, release, name)
    assert person is not None
    assert person.synonyms == []


async def test_synonyms_match_variants_per_key_and_leave_homonyms_unresolved(
    session: AsyncSession,
) -> None:
    release = await _release(session)
    head = await _word(session, release, "пакута", source="klyshka")
    target = await _word(session, release, "му́чанне")
    session.add(_variant(release, target, "му́ка"))
    session.add(_variant(release, target, "му́ка", 2))
    await _word(session, release, "мука́", homonym="I")
    await _word(session, release, "мука́", homonym="II")
    other = await _word(session, release, "боль")
    groups = [
        ["пакута", "Му́ка", "бо́ль"],
        ["пакута", "мука́"],
        ["пакута", "мука"],
    ]
    _synonym_groups(session, release, head, groups)
    await session.flush()

    article = await repository.detail(session, release, head)
    assert article is not None
    exact, ambiguous, unmarked = article.synonyms
    assert [m.word_id for m in exact.members] == [head, target, other]
    assert ambiguous.members[1].word_id is None
    assert unmarked.members[1].word_id is None
    reverse = await repository.detail(session, release, target)
    assert reverse is not None
    assert reverse.synonyms == [exact, unmarked]


async def test_direct_synonym_groups_exclude_only_explicit_conflicts(
    session: AsyncSession,
) -> None:
    release = await _release(session)
    head = await _word(session, release, "галі́на", source="klyshka")
    session.add(_variant(release, head, "галіна"))
    field = await _word(session, release, "ніва")
    groups = [
        ["галі́на", "сук"],
        ["галіна́", "ніва"],
        ["галіна", "лапа"],
        ["галінка", "сучок"],
    ]
    _synonym_groups(session, release, head, groups)
    await session.flush()

    article = await repository.detail(session, release, head)
    assert article is not None
    assert [[m.spelling for m in g.members] for g in article.synonyms] == [
        groups[0],
        groups[2],
        groups[3],
    ]
    reverse = await repository.detail(session, release, field)
    assert reverse is not None
    (area,) = reverse.synonyms
    assert [m.word_id for m in area.members] == [None, field]
