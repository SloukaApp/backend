from datetime import datetime
from decimal import Decimal
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from src.core.schemas import PaginationParams
from src.modules.decks.domain import DeckVisibility
from src.modules.decks.dto import CardWord, DeckName, LinkVisibility, NonBlankContent, NoteMarkdown


class CreateDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeckName


class UpdateDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"minProperties": 1})

    name: DeckName | SkipJsonSchema[None] = None
    visibility: LinkVisibility | SkipJsonSchema[None] = None

    @model_validator(mode="after")
    def validate_patch(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, key) is None for key in self.model_fields_set
        ):
            raise ValueError("Supply at least one field and omit unused fields")
        return self


class DeckPaginationParams(PaginationParams):
    limit: int = Field(default=10, ge=1, le=50)


class DeckResponse(BaseModel):
    id: UUID
    name: str
    visibility: DeckVisibility


class CardCountsResponse(BaseModel):
    total: int
    new: int
    due: int


class DeckListItemResponse(DeckResponse):
    card_counts: CardCountsResponse


class CreateMeaningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definition: NonBlankContent
    dictionary_name: NonBlankContent | None = None
    examples: list[NonBlankContent] = Field(default_factory=list)


class CreateCardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    word: CardWord
    meanings: list[CreateMeaningRequest] = Field(min_length=1)


class UpdateMeaningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definition: NonBlankContent


class UpdateExampleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: NonBlankContent


class UpdateNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: NoteMarkdown | None


class ExampleResponse(BaseModel):
    id: UUID
    text: str


class MeaningResponse(BaseModel):
    id: UUID
    definition: str
    dictionary_name: str | None
    examples: list[ExampleResponse]


class SharedDeckResponse(BaseModel):
    id: UUID
    name: str


class SharedCardItemResponse(BaseModel):
    id: UUID
    word: str


class SharedCardResponse(SharedCardItemResponse):
    meanings: list[MeaningResponse]


class CardListItemResponse(BaseModel):
    id: UUID
    deck_id: UUID
    word: str
    ef: Decimal
    interval: int
    repetitions: int
    is_new: bool
    next_review_at: datetime | None
    learned_at: datetime | None

    @field_validator("ef")
    @classmethod
    def normalize_ease_factor(cls, value: Decimal) -> Decimal:
        return Decimal(format(value.normalize(), "f"))


class CardResponse(CardListItemResponse):
    note: str | None
    meanings: list[MeaningResponse]


class CardNoteResponse(BaseModel):
    note: str | None
