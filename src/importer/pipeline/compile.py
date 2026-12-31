"""Bounded external sort, so only one group of homographs is joined at a time."""

from collections.abc import Generator, Iterable, Iterator
from contextlib import ExitStack
from heapq import merge
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory

from src.importer.catalog import SOURCES
from src.importer.matching.senses import align_senses
from src.importer.matching.words import match_words
from src.importer.parsers.articles import iter_articles
from src.importer.parsers.grammardb import iter_paradigms
from src.modules.dictionaries.dto import Article, Paradigm, WordInput
from src.modules.dictionaries.normalization import lookup_key


def _ordered[T: (Article, Paradigm)](
    items: Iterable[T], model: type[T], directory: Path, chunk_size: int = 3000
) -> Generator[T]:
    # All streams are local, private and temporary. Retain file order within a key.
    paths: list[Path] = []
    for index, chunk in enumerate(batched(items, chunk_size, strict=False)):
        path = directory / f"{model.__name__}-{index}"
        paths.append(path)
        with path.open("w", encoding="utf-8") as stream:
            for item in sorted(chunk, key=lambda entry: lookup_key(entry.lemma)):
                stream.write(item.model_dump_json(exclude_defaults=True))
                stream.write("\n")
    with ExitStack() as stack:
        streams = [stack.enter_context(path.open(encoding="utf-8")) for path in paths]
        runs = [map(model.model_validate_json, stream) for stream in streams]
        yield from merge(*runs, key=lambda entry: lookup_key(entry.lemma))


def _articles(root: Path) -> Iterator[Article]:
    for source in SOURCES:
        if source.code == "grammardb":
            continue
        abbreviations = root / source.abbreviations.name if source.abbreviations else None
        yield from iter_articles(source.code, root / source.data.name, abbreviations)


def compile_words(root: Path) -> Generator[WordInput]:
    grammar = next(source for source in SOURCES if source.code == "grammardb")
    with TemporaryDirectory(prefix="slouka-") as path, ExitStack() as stack:
        directory = Path(path)
        articles = _ordered(_articles(root), Article, directory)
        paradigms = _ordered(iter_paradigms(root / grammar.data.name), Paradigm, directory)
        stack.callback(articles.close)
        stack.callback(paradigms.close)
        yield from match_words(articles, paradigms, align_senses)
