"""Immutable release contents. Child positions are local to a word and its source."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db import BaseModel


class Release(BaseModel):
    __tablename__ = "dictionary_releases"
    __table_args__ = (
        CheckConstraint("state IN ('building','ready','failed')", name="release_state"),
        Index(
            "uq_dictionary_ready", "fingerprint", unique=True, postgresql_where="state = 'ready'"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    fingerprint: Mapped[str]
    compiler_version: Mapped[str]
    state: Mapped[str]
    created_at: Mapped[datetime]
    word_count: Mapped[int] = mapped_column(default=0)
    form_count: Mapped[int] = mapped_column(default=0)


class ActiveRelease(BaseModel):
    __tablename__ = "active_dictionary_release"
    __table_args__ = (CheckConstraint("singleton", name="singleton"),)
    singleton: Mapped[bool] = mapped_column(primary_key=True)
    release_id: Mapped[UUID | None] = mapped_column(ForeignKey(Release.id))


class ReleaseSource(BaseModel):
    __tablename__ = "dictionary_release_sources"
    release_id: Mapped[UUID] = mapped_column(ForeignKey(Release.id), primary_key=True)
    code: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[str]
    checksum: Mapped[str]
    attribution: Mapped[str]
    record_count: Mapped[int] = mapped_column(default=0)


class Word(BaseModel):
    __tablename__ = "words"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    identity: Mapped[str] = mapped_column(unique=True)


class WordVersion(BaseModel):
    __tablename__ = "word_versions"
    __table_args__ = (
        Index("ix_word_lookup", "release_id", "key", postgresql_ops={"key": "varchar_pattern_ops"}),
    )
    release_id: Mapped[UUID] = mapped_column(ForeignKey(Release.id), primary_key=True)
    word_id: Mapped[UUID] = mapped_column(ForeignKey(Word.id), primary_key=True)
    lemma: Mapped[str]
    key: Mapped[str]
    part_of_speech: Mapped[str | None]
    homonym: Mapped[str | None]
    preview: Mapped[str | None]


class SourceRecord(BaseModel):
    __tablename__ = "dictionary_source_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["release_id", "word_id"], ["word_versions.release_id", "word_versions.word_id"]
        ),
        ForeignKeyConstraint(
            ["release_id", "source"],
            ["dictionary_release_sources.release_id", "dictionary_release_sources.code"],
        ),
        UniqueConstraint("release_id", "source", "locator", "word_id", name="uq_record_word"),
        Index(
            "uq_article_locator",
            "release_id",
            "source",
            "locator",
            unique=True,
            postgresql_where="source <> 'grammardb'",
        ),
    )
    release_id: Mapped[UUID] = mapped_column(primary_key=True)
    word_id: Mapped[UUID] = mapped_column(primary_key=True)
    record_no: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str]
    locator: Mapped[str]
    lemma: Mapped[str]
    tag: Mapped[str | None]
    grammar: Mapped[str | None]
    homonym: Mapped[str | None]
    part_of_speech: Mapped[str | None]


class _RecordItem:
    release_id: Mapped[UUID] = mapped_column(primary_key=True)
    word_id: Mapped[UUID] = mapped_column(primary_key=True)
    record_no: Mapped[int] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)


def _source_fk() -> ForeignKeyConstraint:
    columns = ["release_id", "word_id", "record_no"]
    return ForeignKeyConstraint(columns, [f"dictionary_source_records.{c}" for c in columns])


class Spelling(_RecordItem, BaseModel):
    __tablename__ = "word_spellings"
    __table_args__ = (
        _source_fk(),
        Index(
            "ix_spelling_lookup", "release_id", "key", postgresql_ops={"key": "varchar_pattern_ops"}
        ),
    )
    spelling: Mapped[str]
    key: Mapped[str]


class WordForm(_RecordItem, BaseModel):
    __tablename__ = "word_forms"
    __table_args__ = (_source_fk(), Index("ix_form_lookup", "release_id", "key"))
    spelling: Mapped[str]
    key: Mapped[str]
    tag: Mapped[str]
    variant: Mapped[str]
    kind: Mapped[str | None]


class ArticlePart(_RecordItem, BaseModel):
    __tablename__ = "dictionary_article_parts"
    __table_args__ = (
        _source_fk(),
        CheckConstraint("kind IN ('label','phrase','related')", name="article_kind"),
    )
    kind: Mapped[str]
    text: Mapped[str]


class SynonymMember(_RecordItem, BaseModel):
    __tablename__ = "synonym_members"
    __table_args__ = (
        _source_fk(),
        Index("ix_synonym_reverse", "release_id", "key"),
        Index("ix_synonym_owner", "release_id", "word_id"),
    )
    group_no: Mapped[int] = mapped_column(primary_key=True)
    spelling: Mapped[str]
    key: Mapped[str]
    label: Mapped[str | None]


class Sense(BaseModel):
    __tablename__ = "word_senses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["release_id", "word_id"], ["word_versions.release_id", "word_versions.word_id"]
        ),
        CheckConstraint("sense_no > 0", name="sense_number"),
    )
    release_id: Mapped[UUID] = mapped_column(primary_key=True)
    word_id: Mapped[UUID] = mapped_column(primary_key=True)
    sense_no: Mapped[int] = mapped_column(primary_key=True)


class Definition(_RecordItem, BaseModel):
    __tablename__ = "word_definitions"
    __table_args__ = (
        _source_fk(),
        ForeignKeyConstraint(
            ["release_id", "word_id", "sense_no"],
            ["word_senses.release_id", "word_senses.word_id", "word_senses.sense_no"],
            name="fk_definition_sense",
        ),
    )
    sense_no: Mapped[int]
    text: Mapped[str]
    number: Mapped[str | None]
    reference: Mapped[str | None]
    reference_number: Mapped[str | None]


class DefinitionPart(_RecordItem, BaseModel):
    """Ordered examples with optional citations, usage labels and bibliographic notes."""

    __tablename__ = "dictionary_definition_parts"
    __table_args__ = (
        Index("ix_definition_parts_owner", "release_id", "word_id", "record_no", "position"),
        ForeignKeyConstraint(
            ["release_id", "word_id", "record_no", "position"],
            [
                "word_definitions.release_id",
                "word_definitions.word_id",
                "word_definitions.record_no",
                "word_definitions.position",
            ],
        ),
        CheckConstraint("kind IN ('example','label','note')", name="definition_kind"),
    )
    part_no: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]
    text: Mapped[str]
    citation: Mapped[str | None]
