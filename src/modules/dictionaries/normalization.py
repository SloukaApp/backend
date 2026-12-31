"""Shared Belarusian lookup keys. Never use these to replace display spellings."""

import unicodedata

_APOSTROPHES = str.maketrans(dict.fromkeys("’‘ʼ`＇‛ʹ´", "'"))


def _spelling(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).translate(_APOSTROPHES).split())


def synonym_key(text: str) -> str:
    """Keep names distinct from common nouns when linking dictionary spellings."""
    return _spelling(text).replace("\u0301", "")


def accented_key(text: str) -> str:
    return _spelling(text).lower()


def lookup_key(text: str) -> str:
    return accented_key(text).replace("\u0301", "")
