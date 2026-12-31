"""Decode the positional codes in GrammarDB v1.11.

Source: Belarus/GrammarDB, reader/src/main/resources/org/alex73/grammardb/tags/
belarusian_tags.txt. Positions are relative to the complete reading, since a
variant can supply part of the lexical tag.
"""

type _Field = tuple[str, dict[str, str]]

_CASE: _Field = (
    "case",
    {
        "N": "nominative",
        "G": "genitive",
        "D": "dative",
        "A": "accusative",
        "I": "instrumental",
        "L": "locative",
        "V": "vocative",
    },
)
_NUMBER: _Field = ("number", {"S": "singular", "P": "plural"})
_GENDER: _Field = ("gender", {"M": "masculine", "F": "feminine", "N": "neuter", "C": "common"})
_PERSON: _Field = ("person", {"1": "first", "2": "second", "3": "third", "0": "impersonal"})
_DEGREE: _Field = ("degree", {"P": "positive", "C": "comparative", "S": "superlative"})
_ASPECT: _Field = ("aspect", {"P": "perfective", "M": "imperfective"})
_TENSE: _Field = ("tense", {"R": "present", "P": "past", "F": "future", "Q": "pluperfect"})
_INFLECTION: _Field = ("inflection", {"N": "nominal", "A": "adjectival", "0": "invariable"})

# Letters such as P mean different things in different positions. Leave fields
# marked "-" in the source (e.g. the absent gender of a plural) unspecified.
_FIELDS: dict[str, tuple[_Field, ...]] = {
    "N": (
        ("noun_type", {"C": "common", "P": "proper"}),
        ("animacy", {"A": "animate", "I": "inanimate"}),
        ("personal", {"P": "yes", "I": "no"}),
        ("abbreviation", {"B": "shortening", "N": "none", "K": "abbreviation"}),
        _GENDER,
        (
            "declension",
            {
                "0": "indeclinable",
                "1": "first",
                "2": "second",
                "3": "third",
                "4": "irregular",
                "5": "adjectival",
                "6": "mixed",
                "7": "plural only",
            },
        ),
        _CASE,
        _NUMBER,
        _GENDER,  # Substantivized adjectives mark gender on the form.
    ),
    "A": (
        ("adjective_type", {"Q": "qualitative", "R": "relative", "P": "possessive"}),
        _DEGREE,
        _CASE,
        _NUMBER,
        _GENDER,
    ),
    "P": (("voice", {"A": "active", "P": "passive"}), _TENSE, _ASPECT, _CASE, _NUMBER, _GENDER),
    "V": (
        ("transitivity", {"T": "transitive", "I": "intransitive", "D": "ambitransitive"}),
        _ASPECT,
        ("reflexive", {"R": "yes", "N": "no"}),
        ("conjugation", {"1": "first", "2": "second", "3": "irregular"}),
    ),
    "M": (
        _INFLECTION,
        ("numeral_type", {"C": "cardinal", "O": "ordinal", "K": "collective", "F": "fractional"}),
        ("structure", {"S": "simple", "C": "compound"}),
        _GENDER,
        _CASE,
        _NUMBER,
    ),
    "S": (
        _INFLECTION,
        (
            "pronoun_type",
            {
                "P": "personal",
                "R": "reflexive",
                "S": "possessive",
                "D": "demonstrative",
                "E": "definitive",
                "L": "interrogative-relative",
                "N": "negative",
                "F": "indefinite",
            },
        ),
        _PERSON,
        _GENDER,
        _CASE,
        _NUMBER,
    ),
    "R": (
        (
            "derived_from",
            {
                "N": "noun",
                "A": "adjective",
                "M": "numeral",
                "S": "pronoun",
                "G": "converb",
                "V": "verb",
                "E": "particle",
                "I": "preposition",
            },
        ),
        _DEGREE,
    ),
    "C": (("conjunction_type", {"S": "subordinating", "K": "coordinating", "P": "explanatory"}),),
}


def _decode(code: str, fields: tuple[_Field, ...]) -> dict[str, str]:
    return {
        name: values[letter]
        for letter, (name, values) in zip(code, fields, strict=False)
        if letter in values
    }


def _verb_form(code: str) -> dict[str, str]:
    if code == "0":
        return {"verb_form": "infinitive"}
    if code in {"RG", "PG"}:
        return {"verb_form": "converb", **_decode(code, (_TENSE,))}
    if code.startswith("I"):
        return {"mood": "imperative", **_decode(code[1:], (_PERSON, _NUMBER))}
    if code.startswith("P"):
        return _decode(code, (_TENSE, _NUMBER, _GENDER))
    return _decode(code, (_TENSE, _PERSON, _NUMBER))


def grammar_features(tag: str, form_tag: str = "") -> dict[str, str]:
    """Return English grammatical features for a paradigm or a particular reading."""
    code = tag + form_tag
    pos = code[:1]
    features = _decode(code[1:], _FIELDS.get(pos, ()))
    if pos == "N":
        if code[5:6] in {"P", "U"}:
            features["number"] = "plural"
            features["plural_only"] = "yes"
        if code[5:6] in {"S", "U"}:
            features["substantivized"] = "yes"
    elif pos == "V":
        features.update(_verb_form(code[5:]))
    elif pos == "P":
        features["verb_form"] = "participle"
        if code[4:] == "R":
            features["form"] = "short"
    elif code == "A0":
        features["declension"] = "indeclinable"
    elif pos == "A" and code[3:] == "R":
        features["usage"] = "adverbial"
    elif pos == "W":
        features["usage"] = "predicative"
    elif pos == "Z":
        features["usage"] = "parenthetical"
    return features
