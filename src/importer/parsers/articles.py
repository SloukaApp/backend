"""Streaming adapter for the three pinned local article sources."""

from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from src.importer.parsers import klyshka, tsblm, tsbm
from src.importer.parsers.content import read_abbreviations
from src.importer.parsers.html import Node, blocks
from src.modules.dictionaries.dto import Article


def _parse(source: str, root: Node, labels: dict[str, str]) -> Iterator[Article]:
    if source == "tsbm":
        yield from tsbm.parse(root, labels)
    elif source == "tsblm2022":
        yield from tsblm.parse(root, labels)
    else:
        yield klyshka.parse(root)


def iter_articles(source: str, path: Path, abbreviations: Path | None = None) -> Iterator[Article]:
    """Yield articles in source order. A malformed record aborts the import."""
    if source not in {"tsbm", "tsblm2022", "klyshka"}:
        raise ValueError(f"Unknown dictionary source {source!r}")
    labels = read_abbreviations(abbreviations)
    occurrences: Counter[str] = Counter()
    for index, root in enumerate(blocks(path), 1):
        try:
            for article in _parse(source, root, labels):
                # TSBLM lacks anchors and even has identical unnumbered headings.
                key = article.locator
                occurrences[key] += 1
                if occurrences[key] > 1:
                    article = article.model_copy(update={"locator": f"{key}@{occurrences[key]}"})
                yield article
        except ValueError as exc:
            raise ValueError(f"{source} block {index} in {path}: {exc}") from exc
