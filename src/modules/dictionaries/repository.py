from collections import defaultdict
from itertools import batched
from typing import Protocol, cast
from uuid import UUID, uuid7

from sqlalchemy import distinct, func, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.db import BaseModel, constraint_details
from src.modules.dictionaries.domain import GRAMMAR_SOURCE, checked_key
from src.modules.dictionaries.dto import Article, SourceInput, WordInput
from src.modules.dictionaries.errors import InvalidReleaseError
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

type _Rows = defaultdict[type[BaseModel], list[dict[str, object]]]
type _FormRow = tuple[UUID, UUID, int, int, str, str, str, str, str | None]


class _CopyConnection(Protocol):
    async def copy_records_to_table(
        self, table_name: str, *, columns: tuple[str, ...], records: list[_FormRow]
    ) -> str: ...


async def find_ready(session: AsyncSession, fingerprint: str) -> Release | None:
    return await session.scalar(
        select(Release).where(Release.fingerprint == fingerprint, Release.state == "ready")
    )


async def create_release(
    session: AsyncSession, release: Release, sources: tuple[SourceInput, ...]
) -> None:
    session.add(release)
    await session.flush()
    await session.execute(
        insert(ReleaseSource),
        [{"release_id": release.id, **source.model_dump()} for source in sources],
    )


async def get_release(session: AsyncSession, release_id: UUID, *, lock: bool = False) -> Release:
    release = await session.get(Release, release_id, with_for_update=lock)
    if release is None:
        raise InvalidReleaseError("Unknown release")
    return release


async def save_release(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:
        if constraint_details(exc) == ("23505", "uq_dictionary_ready"):
            raise InvalidReleaseError("Equivalent release is already ready") from exc
        raise


async def active_id(session: AsyncSession) -> UUID | None:
    return await session.scalar(select(ActiveRelease.release_id))


async def lock_active(session: AsyncSession) -> ActiveRelease:
    return (await session.scalars(select(ActiveRelease).with_for_update())).one()


async def source_counts(session: AsyncSession, release_id: UUID) -> dict[str, int]:
    rows = await session.execute(
        select(ReleaseSource.code, ReleaseSource.record_count).where(
            ReleaseSource.release_id == release_id
        )
    )
    return dict(rows.all())


async def record_counts(session: AsyncSession, release_id: UUID) -> dict[str, int]:
    # A single GrammarDB paradigm can supply forms to multiple homonyms.
    rows = await session.execute(
        select(SourceRecord.source, func.count(distinct(SourceRecord.locator)))
        .where(SourceRecord.release_id == release_id)
        .group_by(SourceRecord.source)
    )
    return dict(rows.all())


async def content_counts(session: AsyncSession, release_id: UUID) -> tuple[int, int]:
    words = (
        select(func.count())
        .select_from(WordVersion)
        .where(WordVersion.release_id == release_id)
        .scalar_subquery()
    )
    forms = (
        select(func.count())
        .select_from(WordForm)
        .where(WordForm.release_id == release_id)
        .scalar_subquery()
    )
    word_count, form_count = (await session.execute(select(words, forms))).one()
    return word_count, form_count


async def _word_ids(session: AsyncSession, words: tuple[WordInput, ...]) -> dict[str, UUID]:
    identities = [word.identity for word in words]
    await session.execute(
        pg_insert(Word).on_conflict_do_nothing(index_elements=[Word.identity]),
        [{"id": uuid7(), "identity": identity} for identity in identities],
    )
    rows = await session.execute(
        select(Word.identity, Word.id).where(Word.identity.in_(identities))
    )
    return dict(rows.all())


def _article_rows(
    rows: _Rows, record: dict[str, object], article: Article, indices: tuple[int, ...]
) -> None:
    position = 0
    for kind, texts in (
        ("label", article.labels),
        ("phrase", article.phrases),
        ("related", article.related),
    ):
        for text in texts:
            position += 1
            rows[ArticlePart].append({**record, "position": position, "kind": kind, "text": text})

    for group_no, group in enumerate(article.synonyms, 1):
        for position, member in enumerate(group, 1):
            rows[SynonymMember].append(
                {
                    **record,
                    "group_no": group_no,
                    "position": position,
                    "spelling": member.spelling,
                    "key": checked_key(member.spelling),
                    "label": member.label,
                }
            )

    for position, (definition, sense) in enumerate(
        zip(article.definitions, indices, strict=True), 1
    ):
        address = {**record, "position": position}
        rows[Definition].append(
            {
                **address,
                "sense_no": sense,
                "text": definition.text,
                "number": definition.number,
                "reference": definition.reference,
                "reference_number": definition.reference_number,
            }
        )
        parts = [
            *(("label", label, None) for label in definition.labels),
            *(("example", ex.text, ex.citation) for ex in definition.examples),
            *(("note", note, None) for note in definition.notes),
        ]
        for part_no, (kind, text, citation) in enumerate(parts, 1):
            rows[DefinitionPart].append(
                {**address, "part_no": part_no, "kind": kind, "text": text, "citation": citation}
            )


def _word_rows(
    rows: _Rows, forms: list[_FormRow], release_id: UUID, word_id: UUID, word: WordInput
) -> None:
    version = {"release_id": release_id, "word_id": word_id}
    preview = next((d.text for a in word.articles for d in a.definitions if d.text), None)
    if preview and len(preview) > 200:
        preview = preview[:199].rstrip() + "…"
    rows[WordVersion].append(
        {
            **version,
            "lemma": word.lemma,
            "key": checked_key(word.lemma),
            "part_of_speech": word.part_of_speech,
            "homonym": word.homonym,
            "preview": preview,
        }
    )
    for sense in sorted({index for indices in word.sense_indices for index in indices}):
        rows[Sense].append({**version, "sense_no": sense})

    for record_no, fact in enumerate(word.articles + word.paradigms, 1):
        record: dict[str, object] = {**version, "record_no": record_no}
        rows[SourceRecord].append(
            {
                **record,
                "source": fact.source if isinstance(fact, Article) else GRAMMAR_SOURCE,
                "locator": fact.locator,
                "lemma": fact.lemma,
                "part_of_speech": fact.part_of_speech,
                "tag": None if isinstance(fact, Article) else fact.tag,
                "grammar": fact.grammar if isinstance(fact, Article) else None,
                "homonym": fact.homonym if isinstance(fact, Article) else None,
            }
        )
        spellings = fact.spellings
        if fact.lemma != word.lemma and fact.lemma not in spellings:
            spellings = (*spellings, fact.lemma)
        for position, spelling in enumerate(spellings, 1):
            rows[Spelling].append(
                {**record, "position": position, "spelling": spelling, "key": checked_key(spelling)}
            )

        if isinstance(fact, Article):
            indices = word.sense_indices[record_no - 1] if word.sense_indices else ()
            _article_rows(rows, record, fact, indices)
        else:
            for position, form in enumerate(fact.forms, 1):
                forms.append(
                    (
                        release_id,
                        word_id,
                        record_no,
                        position,
                        form.spelling,
                        checked_key(form.spelling),
                        form.tag,
                        form.variant,
                        form.kind,
                    )
                )


async def write_words(
    session: AsyncSession, release_id: UUID, words: tuple[WordInput, ...]
) -> None:
    connection = await session.connection()
    try:
        # Lock conflicting identities in a consistent order across concurrent builds.
        for batch in batched(sorted(words, key=lambda w: w.identity), 1000, strict=False):
            ids = await _word_ids(session, batch)
            rows: _Rows = defaultdict(list)
            forms: list[_FormRow] = []
            for word in batch:
                _word_rows(rows, forms, release_id, ids[word.identity], word)

            # Core executemany in foreign-key order. Keep the ORM identity map small.
            for model in (
                WordVersion,
                SourceRecord,
                Sense,
                Spelling,
                ArticlePart,
                SynonymMember,
                Definition,
                DefinitionPart,
            ):
                if model in rows:
                    await connection.execute(insert(model), rows[model])
            if forms:
                # Use the session's already-started transaction for the largest table.
                raw = await connection.get_raw_connection()
                driver = cast(_CopyConnection, raw.driver_connection)
                await driver.copy_records_to_table(
                    WordForm.__tablename__,
                    columns=(
                        "release_id",
                        "word_id",
                        "record_no",
                        "position",
                        "spelling",
                        "key",
                        "tag",
                        "variant",
                        "kind",
                    ),
                    records=forms,
                )
    except IntegrityError as exc:
        code, constraint = constraint_details(exc)
        if code == "23505" and constraint in {
            "pk_word_versions",
            "uq_record_word",
            "uq_article_locator",
        }:
            raise InvalidReleaseError("Duplicate word identity or source record") from exc
        raise
