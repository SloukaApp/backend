from pydantic import BaseModel, ConfigDict, Field

from src.modules.search.dto import SearchQuery, WordDetail, WordPage, WordQuery


class WordRequest(WordQuery):
    model_config = ConfigDict(extra="forbid")

    query: SearchQuery = Field(
        description="Trimmed lowercase query, 1–200 characters without ASCII controls. "
        "Stress marks are preserved."
    )


class WordPageResponse(WordPage):
    """Unique matching words with all matching readings, paginated by word."""


class WordDetailResponse(WordDetail):
    """Dictionary sources, spellings, forms, senses and synonym groups for one word."""


class SearchRequest(BaseModel):
    query: SearchQuery = Field(
        description="Trimmed lowercase query, 1–200 characters without ASCII controls"
    )
    page: int = Field(default=1, ge=1)


class PaginationResponse(BaseModel):
    requested_page: int
    upstream_current: int
    upstream_total: int = Field(description="Unmodified Verbum Total")
    upstream_relation: str = Field(description="Unmodified Verbum Relation")


class SourceResponse(BaseModel):
    dictionary_id: str
    dictionary_name: str
    article_id: str


class TranslationResponse(BaseModel):
    number: int | None
    text: str
    examples: list[str]


class TranslateEntryResponse(BaseModel):
    word: str
    source: SourceResponse
    alternative_words: list[str]
    homonym: str | None
    grammar: str | None
    phrases: list[str]
    translations: list[TranslationResponse]


class TranslateResponse(BaseModel):
    query: str
    items: list[TranslateEntryResponse]
    suggestions: list[str]
    pagination: PaginationResponse
