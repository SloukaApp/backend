"""Join dictionary headwords and GrammarDB readings one lookup key at a time."""

import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from heapq import merge
from itertools import groupby
from unicodedata import normalize

from src.modules.dictionaries.dto import Article, Paradigm, WordInput
from src.modules.dictionaries.normalization import accented_key, lookup_key

type _AlignSenses = Callable[[tuple[Article, ...]], tuple[tuple[int, ...], ...]]


def _keyed(records: Iterable[Article | Paradigm]) -> Iterator[tuple[str, Article | Paradigm]]:
    previous = ""
    for record in records:
        key = lookup_key(record.lemma)
        if key < previous:
            raise ValueError("Both input streams must be sorted by lookup_key(lemma)")
        previous = key
        yield key, record


def _capitals(text: str) -> tuple[int, ...]:
    # GrammarDB uses NOUN for both common and proper nouns. Ignore stress marks
    # and punctuation when comparing the positions of uppercase letters.
    letters = (c for c in normalize("NFC", text) if c.isupper() or c.islower())
    return tuple(i for i, c in enumerate(letters) if c.isupper())


@dataclass(frozen=True)
class _Reading:
    capitals: tuple[int, ...]
    stresses: frozenset[str]
    pos: str | None
    homonym: str | None

    @classmethod
    def of(cls, record: Article | Paradigm) -> _Reading:
        lemma = lookup_key(record.lemma)
        capitals = _capitals(record.lemma)
        stresses = frozenset(
            accented_key(spelling)
            for spelling in (record.lemma, *record.spellings)
            if "\u0301" in spelling
            and lookup_key(spelling) == lemma
            and _capitals(spelling) == capitals
        )
        pos = record.part_of_speech
        number = record.homonym if isinstance(record, Article) else None
        return cls(
            capitals,
            stresses,
            pos.strip().upper() if pos else None,
            normalize("NFKC", number).strip() if number else None,
        )

    def intersect(self, other: _Reading) -> _Reading | None:
        """Missing marks are unknown. A shared reading must satisfy every source."""
        if self.capitals != other.capitals:
            return None
        if self.pos and other.pos and self.pos != other.pos:
            return None
        if self.homonym and other.homonym and self.homonym != other.homonym:
            return None
        stresses = self.stresses or other.stresses
        if self.stresses and other.stresses:
            stresses = self.stresses & other.stresses
            if not stresses:
                return None
        return _Reading(
            self.capitals, stresses, self.pos or other.pos, self.homonym or other.homonym
        )


@dataclass
class _Word:
    reading: _Reading
    articles: tuple[Article, ...] = ()
    paradigms: list[Paradigm] = field(default_factory=list)

    def build(self, align_senses: _AlignSenses, occurrences: Counter[str]) -> WordInput:
        head: Article | Paradigm
        if self.paradigms and (not self.articles or self.articles[0].source == "klyshka"):
            head = self.paradigms[0]
        else:
            head = self.articles[0]
        # Use lexical facts only. Body edits, shifted file offsets, new forms
        # and changes to inferred grammar must not invalidate existing cards.
        signature = json.dumps(
            (
                accented_key(head.lemma),
                self.reading.capitals,
                self.reading.pos,
                self.reading.homonym,
            )
        )
        # Only lexically indistinguishable records need a local tie-breaker.
        # They cannot be tracked through reordering without stable source IDs.
        occurrences[signature] += 1
        identity = sha256(f"{signature}:{occurrences[signature]}".encode()).hexdigest()
        known_pos = {p.part_of_speech.strip().upper() for p in self.paradigms}
        return WordInput(
            identity=identity,
            lemma=head.lemma,
            part_of_speech=self.reading.pos or (known_pos.pop() if len(known_pos) == 1 else None),
            homonym=self.reading.homonym,
            articles=self.articles,
            paradigms=tuple(self.paradigms),
            sense_indices=align_senses(self.articles) if self.articles else (),
        )


def _add_source(words: list[_Word], source: Iterable[Article]) -> None:
    """Join only mutual single matches. Never merge two articles of the same source."""
    pending = []
    votes: Counter[int] = Counter()
    for article in source:
        reading = _Reading.of(article)
        matches = [
            (i, combined)
            for i, word in enumerate(words)
            if (combined := word.reading.intersect(reading)) is not None
        ]
        votes.update(i for i, _ in matches)
        pending.append((article, reading, matches[0] if len(matches) == 1 else None))

    for article, reading, candidate in pending:
        if candidate is not None and votes[candidate[0]] == 1:
            index, combined = candidate
            words[index].reading = combined
            words[index].articles += (article,)
        else:
            words.append(_Word(reading, (article,)))


def match_words(
    articles: Iterable[Article],
    paradigms: Iterable[Paradigm],
    align_senses: _AlignSenses,
) -> Iterator[WordInput]:
    """Consume both streams in ascending lookup_key(lemma) order, once.

    Only mutually unique, compatible articles share a word. Compare homonym
    numbers only within compatible spellings and parts of speech.
    Variants with another lookup key stay on their original record for search.
    A paradigm can describe several homonyms. Preserve it on each candidate
    and emit an independent word for every otherwise unclaimed paradigm.
    """
    stream = merge(_keyed(articles), _keyed(paradigms), key=lambda item: item[0])
    for _, records in groupby(stream, key=lambda item: item[0]):
        entries: list[Article] = []
        grammar: list[Paradigm] = []
        for _, record in records:
            if isinstance(record, Article):
                entries.append(record)
            else:
                grammar.append(record)

        entries.sort(key=lambda a: (a.source, a.locator))
        words: list[_Word] = []
        synonyms: list[Article] = []
        for source, rows in groupby(entries, key=lambda a: a.source):
            if source == "klyshka":
                synonyms.extend(rows)
            else:
                _add_source(words, rows)

        standalone: list[_Word] = []
        for paradigm in sorted(grammar, key=lambda p: p.locator):
            reading = _Reading.of(paradigm)
            matched = False
            for word in words:
                if word.reading.intersect(reading) is not None:
                    word.paradigms.append(paradigm)
                    matched = True
            if not matched:
                standalone.append(_Word(reading, paradigms=[paradigm]))
        words.extend(standalone)

        # An unmarked synonym headword must not absorb several readings or
        # become an extra result for all of their inflected forms.
        _add_source(words, synonyms)
        occurrences: Counter[str] = Counter()
        for word in words:
            yield word.build(align_senses, occurrences)
