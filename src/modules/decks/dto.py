from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from src.core.schemas import Page
from src.modules.decks.domain import MAX_DECK_NAME_LENGTH, DeckVisibility

DeckName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=MAX_DECK_NAME_LENGTH, pattern=r"^[^\x00]+$"
    ),
]


class CreateDeckInput(BaseModel):
    name: DeckName


type LinkVisibility = Literal[DeckVisibility.PRIVATE, DeckVisibility.BY_LINK]


class UpdateDeckInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeckName | None = None
    visibility: LinkVisibility | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, key) is None for key in self.model_fields_set
        ):
            raise ValueError("Supply at least one field and omit unused fields")
        return self


class DeckResult(BaseModel):
    id: UUID
    name: str
    visibility: DeckVisibility


class CardCounts(BaseModel):
    total: int
    new: int
    due: int


class DeckListItem(DeckResult):
    card_counts: CardCounts


DeckListResult = Page[DeckListItem]


# Bound the indexed value so that it fits in a PostgreSQL B-tree entry, including UTF-8 words.
CardWord = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=512, min_length=1, pattern=r"^[^\x00]+$"),
]
NonBlankContent = Annotated[str, StringConstraints(pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
NoteMarkdown = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]


class CreateMeaningInput(BaseModel):
    definition: NonBlankContent
    dictionary_name: NonBlankContent | None = None
    examples: list[NonBlankContent] = Field(default_factory=list)


class CreateCardInput(BaseModel):
    word: CardWord
    meanings: list[CreateMeaningInput] = Field(min_length=1)


class UpdateMeaningInput(BaseModel):
    definition: NonBlankContent


class UpdateExampleInput(BaseModel):
    text: NonBlankContent


class UpdateNoteInput(BaseModel):
    note: NoteMarkdown | None


class ExampleResult(BaseModel):
    id: UUID
    text: str


class MeaningResult(BaseModel):
    id: UUID
    definition: str
    dictionary_name: str | None
    examples: list[ExampleResult]


class SharedDeckResult(BaseModel):
    id: UUID
    name: str


class SharedCardItemResult(BaseModel):
    id: UUID
    word: str


class SharedCardResult(SharedCardItemResult):
    meanings: list[MeaningResult]


class CardProgress(BaseModel):
    ef: Decimal
    interval: int
    repetitions: int
    is_new: bool
    next_review_at: datetime | None
    learned_at: datetime | None


class CardListItem(CardProgress):
    id: UUID
    deck_id: UUID
    word: str


class CardResult(CardListItem):
    note: str | None
    meanings: list[MeaningResult]


class CardNoteResult(BaseModel):
    note: str | None


class ReviewCardContent(BaseModel):
    word: str
    definitions: list[str]
