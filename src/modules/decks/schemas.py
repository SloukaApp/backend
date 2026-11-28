from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.core.schemas import PaginationParams
from src.modules.decks.domain import DeckVisibility
from src.modules.decks.dto import DeckName


class CreateDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeckName


class UpdateDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeckName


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
