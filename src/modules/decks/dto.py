from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, StringConstraints

from src.modules.decks.domain import MAX_DECK_NAME_LENGTH, DeckVisibility

DeckName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=MAX_DECK_NAME_LENGTH, pattern=r"^[^\x00]+$"
    ),
]


class CreateDeckInput(BaseModel):
    name: DeckName


class UpdateDeckInput(BaseModel):
    name: DeckName | None = None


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


class DeckListResult(BaseModel):
    items: list[DeckListItem]
    total: int
    limit: int
    offset: int
