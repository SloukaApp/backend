"""Structured facts common to the offline compiler and the dictionary writer."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict


class Fact(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Example(Fact):
    text: str
    citation: str | None = None


class Definition(Fact):
    text: str
    number: str | None = None
    labels: tuple[str, ...] = ()
    examples: tuple[Example, ...] = ()
    notes: tuple[str, ...] = ()
    reference: str | None = None
    reference_number: str | None = None


class Synonym(Fact):
    spelling: str
    label: str | None = None


class Article(Fact):
    """One dictionary record. The locator is unique within a source revision."""

    source: str
    locator: str
    lemma: str
    homonym: str | None = None
    part_of_speech: str | None = None
    grammar: str | None = None
    spellings: tuple[str, ...] = ()
    definitions: tuple[Definition, ...] = ()
    labels: tuple[str, ...] = ()
    phrases: tuple[str, ...] = ()
    related: tuple[str, ...] = ()
    synonyms: tuple[tuple[Synonym, ...], ...] = ()


class Form(Fact):
    spelling: str
    tag: str
    variant: str = ""
    kind: str | None = None


class Paradigm(Fact):
    locator: str
    lemma: str
    tag: str
    part_of_speech: str
    spellings: tuple[str, ...] = ()
    forms: tuple[Form, ...] = ()


class WordInput(Fact):
    """The same positive sense index joins definitions across articles of one word."""

    identity: str
    lemma: str
    part_of_speech: str | None = None
    homonym: str | None = None
    paradigms: tuple[Paradigm, ...] = ()
    articles: tuple[Article, ...] = ()
    # One row per article, one index per definition, in input order.
    sense_indices: tuple[tuple[int, ...], ...] = ()


class SourceInput(Fact):
    code: str
    version: str
    checksum: str
    attribution: str
    record_count: int


class ReleaseInput(Fact):
    compiler_version: str
    sources: tuple[SourceInput, ...]


class ReleaseInfo(Fact):
    id: UUID
    state: str
    word_count: int
    form_count: int
