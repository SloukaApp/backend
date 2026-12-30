"""Semantic units shared by the two explanatory dictionaries."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from src.importer.parsers.html import SUPERSCRIPTS, Node, clean
from src.modules.dictionaries.dto import Article, Definition, Example
from src.modules.dictionaries.normalization import lookup_key

_DIGITS = str.maketrans(SUPERSCRIPTS, "0123456789")
_HOMONYM = re.compile(rf"^([{SUPERSCRIPTS}]+)")
_NUMBER = re.compile(r"(\d+|[IVXL]+)\.")
_INLINE = re.compile(r"(?<!\S)(?:[А-ЯЁІЎ][а-яёіў]+(?![\ẃ])|У (?=[А-ЯЁІЎа-яёіў])|тое, што і )")
_SEE = re.compile(r"\bгл[.,](?=\s|$)", re.I)
_REFERENCE = re.compile(
    r"\b(?:гл[.,]|тое,? што і|паводле знач\. дзеясл\.|"
    r"(?:незак|зак|зал|жан|муж|аднакр|мнагакр|прысл|прым|памянш(?:\.-ласк)?|ласк|"
    r"дзеепрым(?:\. зал)?(?:\. пр)?)\. (?:да|ад))\s+"
    rf"(?:«([^»]+)»|((?:\.\.\.)?[а-яёіў́’'‑-]+(?:\.\.\.)?))\s*([{SUPERSCRIPTS}]+)?",
    re.I,
)
_POS = {
    "зак.": "VERB",
    "незак.": "VERB",
    "дзеясл.": "VERB",
    "прым.": "ADJ",
    "прысл.": "ADV",
    "прыназ.": "ADP",
    "займ.": "PRON",
    "ліч.": "NUM",
    "выкл.": "INTJ",
    "часц.": "PART",
    "часціца": "PART",
    "наз.": "NOUN",
}


def read_abbreviations(path: Path | None) -> dict[str, str]:
    """Both lists have unindented aliases followed by one or more indented lines."""
    if path is None:
        return {}
    result: dict[str, str] = {}
    aliases: list[str] = []
    with path.open(encoding="utf-8-sig") as stream:
        for raw in stream:
            value = clean(raw)
            if not value or value.startswith("#"):
                continue
            if raw[0].isspace():
                if not aliases:
                    raise ValueError(f"Abbreviation without a key in {path}")
                for key in aliases:
                    result[key] = f"{result[key]} {value}" if key in result else value
            else:
                if aliases and aliases[-1] in result:
                    aliases.clear()
                aliases.append(value)
    if not aliases or aliases[-1] not in result:
        raise ValueError(f"Missing abbreviation expansion in {path}")
    return result


@dataclass(slots=True)
class Part:
    kind: str
    text: str
    title: str | None = None
    anchor: str | None = None

    def label(self, abbreviations: dict[str, str]) -> str:
        word = clean(self.text)
        title = self.title or abbreviations.get(word) or abbreviations.get(word.lower())
        return f"{word} ({clean(title)})" if title else word


def parts(node: Node) -> Iterator[Part]:
    """Keep text fragments adjacent, especially accents and hyphenated suffixes."""
    for child in node.children:
        if isinstance(child, str):
            for fragment in re.split(r"(//)", child) if "//" in child else [child]:
                if fragment:
                    yield Part("text", fragment)
        elif child.has_class("hw"):
            yield Part("head", child.text(), anchor=child.attrs.get("id"))
        elif child.tag == "v-abbr":
            yield Part("label", child.text(), child.attrs.get("data-bs-title"))
        elif child.tag == "v-ex":
            yield Part("example", child.text())
        elif "midnightblue" in (child.attrs.get("style") or ""):
            yield Part("note", child.text())
        elif child.tag in {"strong", "b"} and _NUMBER.fullmatch(clean(child.text())):
            yield Part("number", clean(child.text()))
        elif child.tag == "sup":
            yield Part("sup", child.text())
        else:
            yield from parts(child)


def _pos(grammar: str, labels: list[str]) -> str | None:
    # "з ліч. 2, 3, 4" describes the noun's declension, not a numeral.
    if "з ліч." in grammar:
        labels = [label for label in labels if label != "ліч."]
    tags = {_POS[label] for label in labels if label in _POS}
    if tags:
        return next(iter(tags)) if len(tags) == 1 else None
    if {"м.", "ж.", "н.", "мн."}.intersection(labels):
        return "NOUN"
    # Most adjectives and some verbs carry inflections without an explicit POS.
    forms = lookup_key(grammar).replace("‑", "-")
    if re.match(r"-(?:ая, -(?:ае|ое)|яя, -яе)\b", forms):
        return "ADJ"
    if re.match(r"-\w+[ую](?:ся)?, -\w+ш(?:ся)?, -\w+(?:е|іць|ыць|ецца|іцца|ыцца)\b", forms):
        return "VERB"
    return None


@dataclass
class Sense:
    number: str | None = None
    text: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    examples: list[Example] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def definition(self) -> Definition:
        text = clean("".join(self.text))
        match = _REFERENCE.search(text)
        return Definition(
            number=self.number,
            text=text,
            reference=(match[1] or match[2]) if match else None,
            reference_number=match[3].translate(_DIGITS) if match and match[3] else None,
            labels=tuple(self.labels),
            examples=tuple(self.examples),
            notes=tuple(self.notes),
        )


@dataclass
class Entry:
    lemma: str
    locator: str
    homonym: str | None
    grammar: str
    pos: str | None
    variants: tuple[str, ...]
    labels: list[str]
    senses: list[Sense] = field(default_factory=list)
    phrases: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)

    def current(self) -> Sense:
        if not self.senses:
            self.senses.append(Sense())
        return self.senses[-1]

    def article(self, source: str) -> Article:
        if not (self.senses or self.phrases or self.related):
            raise ValueError(f"Missing content for {source} {self.locator}")
        return Article(
            source=source,
            locator=self.locator,
            lemma=self.lemma,
            homonym=self.homonym,
            part_of_speech=self.pos,
            grammar=self.grammar or None,
            spellings=self.variants,
            labels=tuple(self.labels),
            definitions=tuple(sense.definition() for sense in self.senses),
            phrases=tuple(self.phrases),
            related=tuple(self.related),
        )


def header(node: Node, abbreviations: dict[str, str], *, inline: bool) -> Entry:
    tokens = list(parts(node))
    first = next((i for i, t in enumerate(tokens) if clean(t.text)), None)
    if first is None or tokens[first].kind != "head":
        raise ValueError("Expected an explanatory headword")
    head = tokens[first]
    lemma = clean(head.text)
    tail = tokens[first + 1 :]
    raw = "".join(t.text for t in tail)
    homonym = None
    match = _HOMONYM.match(raw.lstrip())
    if match:
        homonym = match[1].translate(_DIGITS)
    elif tail and tail[0].kind == "sup" and re.fullmatch("[IVXL]+", tail[0].text):
        homonym = tail[0].text

    # Track the character range so that even a tagged reference target (hw)
    # cannot become a spelling and labels stay on the correct side of the split.
    boundary = _SEE.search(raw)
    if inline and not boundary:
        boundary = _INLINE.search(raw) or re.search(r"прысл\. да (?=\w+ \(у знач\.)", raw)
    start, end = len(raw), len(raw)
    if boundary:
        start = boundary.start()
        if raw[:start].endswith("(") and ")" in raw[start:]:
            end = raw.index(")", start) + 1
            start -= 1
    grammar = clean(raw[:start].rstrip() + raw[end:])
    if homonym:
        grammar = grammar[len(homonym) :]
    grammar = grammar.strip(",; ")
    definition = clean(raw[start:end])
    if definition.startswith("(") and definition.endswith(")"):
        definition = definition[1:-1]
    variants: list[str] = []
    labels: list[Part] = []
    sense_labels: list[str] = []
    position = 0
    for token in tail:
        in_definition = start <= position < end
        if token.kind == "head" and not in_definition:
            variants.append(clean(token.text))
        if token.kind == "label" and any(c.isalpha() for c in token.text):
            if in_definition and not definition.startswith(token.text + " да "):
                sense_labels.append(token.label(abbreviations))
            else:
                labels.append(token)
        position += len(token.text)
    entry = Entry(
        lemma=lemma,
        locator=head.anchor or lemma + (f"#{homonym}" if homonym else ""),
        homonym=homonym,
        grammar=grammar if grammar != "." else "",
        pos=_pos(grammar, [clean(t.text) for t in labels]),
        variants=tuple(variants),
        labels=[t.label(abbreviations) for t in labels],
    )
    if definition:
        entry.current().text.append(definition)
        entry.current().labels.extend(sense_labels)
    return entry


def paragraphs(root: Node) -> Iterator[Node]:
    for child in root.children:
        if isinstance(child, Node) and child.tag in {"p", "table"}:
            yield child
        elif isinstance(child, Node) or clean(child):
            raise ValueError("Unexpected content outside explanatory paragraphs")


def add_content(entry: Entry, node: Node, abbreviations: dict[str, str], *, tsbm: bool) -> None:
    tokens = list(parts(node))
    if not tokens:
        return
    first = tokens[0]
    if first.kind == "number" and len(tokens) > 1:
        entry.senses.append(Sense(number=first.text[:-1]))
        tokens.pop(0)
    elif node.has_class("ms-3"):
        entry.senses.append(Sense())
    elif (
        tsbm
        and not entry.senses
        and all(t.kind == "label" or not any(c.isalnum() for c in t.text) for t in tokens)
    ):
        entry.labels.extend(t.label(abbreviations) for t in tokens if t.kind == "label")
        return
    elif entry.senses:
        entry.current().text.append(" ")

    sense = entry.current()
    after_example = False
    for token in tokens:
        value = clean(token.text)
        if token.kind == "example":
            after_example = True
            for example in value.split("□") if tsbm else [value]:
                if example.strip():
                    sense.examples.append(Example(text=example.strip()))
        elif token.kind == "note":
            if not value:
                continue
            previous = sense.examples[-1] if after_example and sense.examples else None
            if previous and (not previous.citation or value in {".", ";", ","}):
                sense.examples[-1] = Example(
                    text=previous.text, citation=(previous.citation or "") + value
                )
            elif sense.notes and value in {".", ";", ","}:
                sense.notes[-1] += value
            else:
                sense.notes.append(value)
        elif value == "//":
            after_example = False
            # Several shades of a numbered meaning may share one physical paragraph.
            sense = Sense(number=sense.number)
            entry.senses.append(sense)
        elif after_example and value in {".", ",", ";", ":", "!", "?"} and sense.examples:
            last = sense.examples[-1]
            if last.citation:
                sense.examples[-1] = Example(text=last.text, citation=last.citation + value)
            else:
                sense.examples[-1] = Example(text=last.text + value)
        else:
            if value:
                after_example = False
            if token.kind == "label" and any(c.isalpha() for c in value):
                sense.labels.append(token.label(abbreviations))
            sense.text.append(token.text)
