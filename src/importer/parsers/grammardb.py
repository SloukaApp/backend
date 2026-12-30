"""Read the Wordlist XML members of the pinned GrammarDB 1.11.0 release."""

from collections.abc import Iterator
from pathlib import Path
from xml.etree.ElementTree import Element, iterparse
from zipfile import ZipFile

from src.modules.dictionaries.dto import Form, Paradigm

# Keep properness, participles and other finer distinctions in the original tags.
_POS = {
    "N": "NOUN",
    "A": "ADJ",
    "V": "VERB",
    "P": "VERB",
    "M": "NUM",
    "S": "PRON",
    "R": "ADV",
    "C": "CCONJ",
    "I": "ADP",
    "E": "PART",
    "Y": "INTJ",
    "W": "ADV",
    "Z": "X",
}


def _lemma(element: Element) -> str:
    lemma = element.get("lemma", "").strip()
    if not lemma:
        raise ValueError(f"Missing GrammarDB {element.tag} lemma")
    return lemma.replace("+", "\u0301")


def _part_of_speech(tag: str, locator: str) -> str:
    if tag.startswith("CS"):
        return "SCONJ"
    part = _POS.get(tag[:1])
    if part is None:
        raise ValueError(f"Unknown GrammarDB part of speech for pdgId {locator}")
    return part


def _paradigm(element: Element, locator: str) -> Paradigm:
    lemma = _lemma(element)
    tag = element.get("tag", "")
    spellings: dict[str, None] = {}
    forms: list[Form] = []
    parts: set[str] = set()
    for variant in element.iterfind("Variant"):
        spelling = _lemma(variant)
        if spelling != lemma:
            spellings[spelling] = None
        variant_id = variant.get("id", "")
        # A variant can supply the end of the paradigm tag or the entire tag.
        # Keep the common prefix on the paradigm and the rest on each reading.
        suffix = variant.get("tag", "")
        parts.add(_part_of_speech(tag + suffix, locator))
        kind = variant.get("type") or element.get("type")
        for form in variant.iterfind("Form"):
            text = (form.text or "").strip()
            if not text:
                # Empty inflection slots have no lookup spelling. An empty tag,
                # on the other hand, is valid for e.g. a preposition.
                continue
            forms.append(
                Form(
                    spelling=text.replace("+", "\u0301"),
                    tag=suffix + form.attrib["tag"],
                    variant=variant_id,
                    kind=form.get("type") or kind,
                )
            )

    if len(parts) > 1:
        raise ValueError(f"Conflicting GrammarDB parts of speech for pdgId {locator}")
    return Paradigm(
        locator=locator,
        lemma=lemma,
        tag=tag,
        part_of_speech=parts.pop() if parts else _part_of_speech(tag, locator),
        spellings=tuple(spellings),
        forms=tuple(forms),
    )


def iter_paradigms(path: Path) -> Iterator[Paradigm]:
    """Stream one fact per pdgId in archive order, retaining only IDs across records."""
    seen: set[int] = set()
    with ZipFile(path) as archive:
        for member in archive.infolist():
            if not member.filename.endswith(".xml"):
                continue
            with archive.open(member) as stream:
                events = iterparse(stream, events=("start", "end"))
                _, root = next(events)
                if root.tag != "Wordlist":
                    raise ValueError(f"Expected GrammarDB Wordlist in {member.filename}")
                for event, element in events:
                    if event != "end" or element.tag != "Paradigm":
                        continue
                    locator = element.get("pdgId", "")
                    if not locator.isdecimal():
                        raise ValueError(f"Invalid GrammarDB pdgId in {member.filename}")
                    identifier = int(locator)
                    if identifier in seen:
                        raise ValueError(f"Duplicate GrammarDB pdgId {locator}")
                    seen.add(identifier)
                    yield _paradigm(element, locator)
                    root.clear()
    if not seen:
        raise ValueError("No GrammarDB paradigms found")
