from uuid import UUID

from pydantic import BaseModel, ConfigDict

from src.modules.decks.domain import DeckVisibility
from src.modules.decks.dto import DeckName


class CreateDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeckName


class UpdateDeckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeckName


class DeckResponse(BaseModel):
    id: UUID
    name: str
    visibility: DeckVisibility
