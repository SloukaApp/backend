from enum import StrEnum

MAX_DECK_NAME_LENGTH = 100


class DeckVisibility(StrEnum):
    PRIVATE = "private"
    BY_LINK = "by_link"
    PUBLIC = "public"
