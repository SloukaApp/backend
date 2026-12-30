"""Symmetric lexical evidence for the primary meaning of one definition."""

import re
from dataclasses import dataclass
from typing import NamedTuple

from src.modules.dictionaries.dto import Definition
from src.modules.dictionaries.normalization import accented_key, lookup_key

_DASHES = str.maketrans("‑‐–—", "----")
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_TOKENS = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*")
_NUMERIC_SYMBOLS = str.maketrans("−⁄∕", "-//")
# Keep signs and separators in the exact key, outside the learned word features.
_NUMERIC_TOKENS = re.compile(_TOKENS.pattern + r"|(?<=\d)[.,:](?=\d)|[+±%‰°/×<>≤≥=-]")
# A spaced slash introduces usage notes unless it separates two numbers.
# A double slash introduces a subsidiary sense.
# Neither can justify linking the entire definition to a different head sense.
_SECONDARY = re.compile(r"//|(?<!\d) / | / (?!\d)")
_ORIGIN = re.compile(r"\s+\[(?:ад )?[а-яёіў]+\. [^][]+\]\.?$")
_PERSON = re.compile(r"^\(1 і 2 ас\. (?:звычайна )?не ўжыв\.\)[.,;]?\s*")
_PREFIX = re.compile(
    r"^(?:(?:-[а-яёіў]{1,4}|разм|уст|кніжн|абл|пагард|перан|спец|жарт|"
    r"у знач\. прым|каго-што|што|чаго|каго|чым|і без дап)\.[,;]?\s+)+"
)
_SCOPE = re.compile(r"(?:\((?:пра|аб) ([^()]+)\)|^(?:пра|аб) ([^:]+):)")
_REFERENCE = re.compile(r"^(?:гл\.|тое,? што і|(?:не)?зак\. да|зал\. да)\s")
_POINTER = re.compile(
    r"(гл\.|тое,? што і|(?:не)?зак\. да|зал\. да)\s+"
    r"([а-яёіў'\-\u0301]+)\s*([0-9⁰¹²³⁴⁵⁶⁷⁸⁹]*)\s*"
    r"(?:\((?:у|ў|да) ([0-9, і-]+) знач\.\))?\.?"
)
_FUNCTION_WORDS = (
    "або быць без вось для дзе дзе-н каб калі які якая якое якія якіх яго чым каму каго што "
    "хто чаго чым-н што-н каго-н чаго-н толькі той тое так такі такія такім пад пра пры цераз "
    "гэта гэтага інш знач напр мае адносіны адносіцца прызначаны"
)
_STOP = frozenset(_FUNCTION_WORDS.split())


class Reference(NamedTuple):
    target: str
    homonym: str
    sense: str


@dataclass(frozen=True, slots=True)
class Gloss:
    text: str
    qualifiers: tuple[bool, bool, tuple[str, ...]]
    reference: Reference | None
    restricted: bool
    words: tuple[str, ...]
    stems: frozenset[str]
    trigrams: frozenset[str]


def describe(definition: Definition) -> Gloss:
    """Discard editorial material without changing the display text in the DTO."""
    main = _SECONDARY.split(accented_key(definition.text), 1)[0].strip()
    main = _PERSON.sub("", _ORIGIN.sub("", main.translate(_DASHES)))
    labels = []
    for label in definition.labels:
        if label in {"/", "//"}:
            break
        labels.append(lookup_key(label).rstrip("."))
    figurative = not {"перан", "пераноснае", "пераносна"}.isdisjoint(labels) or bool(
        re.search(r"\bперан\.", main)
    )
    main = _PREFIX.sub("", main)
    # The DTO ordinal identifies a homonym. The number in "(у 2 знач.)"
    # identifies a sense. Require both, including when one source omits one.
    reference = None
    target = accented_key(definition.reference or "")
    ordinal = (definition.reference_number or "").translate(_SUPERSCRIPTS)
    pointer = _POINTER.fullmatch(main)
    if (
        pointer
        and (not target or lookup_key(target) == lookup_key(pointer[2]))
        and (not ordinal or not pointer[3] or ordinal == pointer[3].translate(_SUPERSCRIPTS))
    ):
        kind, word, number, sense = pointer.groups("")
        reference = Reference(target or word, ordinal or number.translate(_SUPERSCRIPTS), sense)
        main = kind
    elif target or ordinal:
        reference = Reference(target, ordinal, "")

    main = lookup_key(main)
    scopes = {a or b for a, b in _SCOPE.findall(main)}
    for note in (*labels, *definition.notes):
        if match := re.fullmatch(r"\(?(?:пра|аб) ([^()]+)\)?", lookup_key(note)):
            scopes.add(match[1])
    tokens = _TOKENS.findall(main)
    negated = not {"не", "ні", "няма", "без"}.isdisjoint(tokens)
    # Unparsed lists of references, numerical limits, dates, etc. require
    # exact agreement. A high lexical score cannot erase one changed digit.
    numeric = any(c.isnumeric() for c in main)
    exact = _NUMERIC_TOKENS.findall(main.translate(_NUMERIC_SYMBOLS)) if numeric else tokens
    restricted = bool(reference or numeric or _REFERENCE.match(main) or "гл." in main)
    words = tuple(word for word in tokens if len(word) > 2 and word not in _STOP)
    return Gloss(
        " ".join(exact),
        (figurative, negated, tuple(sorted(scopes))),
        reference,
        restricted,
        words,
        frozenset(word[:5] for word in words),
        frozenset(word[i : i + 3] for word in words for i in range(len(word) - 2)),
    )


class Features(NamedTuple):
    intercept: float
    exact_words: float
    common_stems: float
    character_overlap: float
    first_stem: float
    shared_count: float


def _dice(left: frozenset[str], right: frozenset[str]) -> float:
    return 2 * len(left & right) / (len(left) + len(right)) if left and right else 0.0


def features(a: Gloss, b: Gloss) -> Features:
    # No position, source, headword, definition number or examples. Positions
    # supply noisy training targets and must never leak into the predictor.
    x, y = a.words, b.words
    return Features(
        1.0,
        _dice(frozenset(x), frozenset(y)),
        _dice(a.stems, b.stems),
        _dice(a.trigrams, b.trigrams),
        float(bool(x and y and x[0][:5] == y[0][:5])),
        min(len(a.stems & b.stems), 4) / 4,
    )
