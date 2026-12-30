"""Shared Belarusian lookup keys. Never use these to replace display spellings."""

import unicodedata

_APOSTROPHES = str.maketrans(dict.fromkeys("’‘ʼ`＇‛ʹ´", "'"))


def accented_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).lower().translate(_APOSTROPHES).split())


def lookup_key(text: str) -> str:
    return accented_key(text).replace("\u0301", "")
