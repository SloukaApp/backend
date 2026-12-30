from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field


def normalize_query(value: str) -> str:
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("Query must contain 1–200 characters without control characters")
    value = value.strip().lower()
    if not 1 <= len(value) <= 200:
        raise ValueError("Query must contain 1–200 characters without control characters")
    return value


SearchQuery = Annotated[str, AfterValidator(normalize_query)]


class SearchInput(BaseModel):
    query: SearchQuery
    page: int = Field(default=1, ge=1)


class Pagination(BaseModel):
    requested_page: int
    upstream_current: int
    upstream_total: int
    upstream_relation: str


class Source(BaseModel):
    dictionary_id: str
    dictionary_name: str
    article_id: str


class DictionaryEntry(BaseModel):
    word: str
    source: Source


class LexicalEntry(DictionaryEntry):
    alternative_words: list[str]
    homonym: str | None
    grammar: str | None
    phrases: list[str]


class DefinitionExample(BaseModel):
    text: str
    citation: str | None


class Definition(BaseModel):
    number: int | None
    text: str
    examples: list[DefinitionExample]
    notes: list[str]


class Translation(BaseModel):
    number: int | None
    text: str
    examples: list[str]


class SearchEntry(LexicalEntry):
    definitions: list[Definition]
    related: list[str]


class TranslateEntry(LexicalEntry):
    translations: list[Translation]


class SynonymsEntry(DictionaryEntry):
    synonyms: str


class DictionaryResult[EntryType: DictionaryEntry](BaseModel):
    query: str
    items: list[EntryType]
    suggestions: list[str]
    pagination: Pagination


SearchResult = DictionaryResult[SearchEntry]
TranslateResult = DictionaryResult[TranslateEntry]
SynonymsResult = DictionaryResult[SynonymsEntry]


class WordQuery(BaseModel):
    query: SearchQuery
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=2147483647)


class Reading(BaseModel):
    kind: Literal["lemma", "variant", "form"]
    spelling: str
    tag: str | None = None
    features: dict[str, str] = Field(default_factory=dict)


class WordSummary(BaseModel):
    id: UUID
    lemma: str
    homonym: str | None
    part_of_speech: str | None
    preview: str | None
    matches: list[Reading]


class WordPage(BaseModel):
    query: str
    items: list[WordSummary]
    total: int
    limit: int
    offset: int
    suggestions: list[str]


class WordSource(BaseModel):
    source: str
    version: str
    attribution: str
    locator: str
    lemma: str
    homonym: str | None
    grammar: str | None
    part_of_speech: str | None
    tag: str | None
    features: dict[str, str]
    labels: list[str]
    phrases: list[str]
    related: list[str]


class WordFormResult(BaseModel):
    spelling: str
    tag: str
    variant: str
    kind: str | None
    features: dict[str, str]
    locator: str


class WordDefinition(BaseModel):
    source: str
    locator: str
    text: str
    number: str | None
    labels: list[str]
    notes: list[str]
    examples: list[DefinitionExample]
    reference: str | None
    reference_number: str | None


class WordSense(BaseModel):
    number: int
    definitions: list[WordDefinition]


class SynonymResult(BaseModel):
    spelling: str
    label: str | None
    word_id: UUID | None


class SynonymGroup(BaseModel):
    source: str
    locator: str
    members: list[SynonymResult]


class WordDetail(BaseModel):
    id: UUID
    lemma: str
    homonym: str | None
    part_of_speech: str | None
    sources: list[WordSource]
    spellings: list[str]
    forms: list[WordFormResult]
    senses: list[WordSense]
    synonyms: list[SynonymGroup]
