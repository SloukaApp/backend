from datetime import datetime
from uuid import UUID, uuid7

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.schema import FetchedValue

from src.core.db import BaseModel
from src.modules.decks.domain import MAX_DECK_NAME_LENGTH, DeckVisibility

DECK_NAME_INDEX = "uq_decks_user_name_lower"


class Deck(BaseModel):
    __tablename__ = "decks"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(MAX_DECK_NAME_LENGTH))
    visibility: Mapped[DeckVisibility] = mapped_column(
        Enum(
            DeckVisibility,
            native_enum=False,
            length=10,
            values_callable=lambda members: [member.value for member in members],
            create_constraint=True,
            name="visibility",
        ),
        server_default=DeckVisibility.PRIVATE.value,
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), server_onupdate=FetchedValue()
    )

    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="name_nonempty"),
        Index(DECK_NAME_INDEX, user_id, func.lower(name), unique=True),
    )
