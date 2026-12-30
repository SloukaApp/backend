"""Conservative one-to-one matching across the sources of a single WordInput."""

from collections import defaultdict
from itertools import combinations, count
from math import inf

from src.importer.matching.classifier import MODEL, score
from src.importer.matching.features import Features, Gloss, describe
from src.modules.dictionaries.dto import Article
from src.modules.dictionaries.normalization import accented_key, lookup_key

type Scores = dict[tuple[int, int], float]


def pair_scores(left: dict[int, Gloss], right: dict[int, Gloss], weights: Features) -> Scores:
    return {
        (i, j): value
        for i, a in left.items()
        for j, b in right.items()
        if (value := score(a, b, weights)) is not None
    }


def links(scores: Scores, threshold: float) -> set[tuple[int, int]]:
    """Require an unambiguous winner in *both* directions, even at the cutoff."""
    rows: dict[int, list[float]] = defaultdict(list)
    columns: dict[int, list[float]] = defaultdict(list)
    for (i, j), value in scores.items():
        rows[i].append(value)
        columns[j].append(value)

    def wins(value: float, options: list[float]) -> bool:
        # A tie between exact duplicates is ambiguous too.
        return sum(other == inf or other > value - 1.0 for other in options) == 1

    return {
        (i, j)
        for (i, j), value in scores.items()
        if value >= threshold and wins(value, rows[i]) and wins(value, columns[j])
    }


def _compatible(a: Article, b: Article) -> bool:
    if a.homonym and b.homonym and a.homonym != b.homonym:
        return False
    if a.part_of_speech and b.part_of_speech and a.part_of_speech != b.part_of_speech:
        return False
    if "\u0301" in a.lemma and "\u0301" in b.lemma:
        return accented_key(a.lemma) == accented_key(b.lemma)
    return lookup_key(a.lemma) == lookup_key(b.lemma)


def align_senses(articles: tuple[Article, ...]) -> tuple[tuple[int, ...], ...]:
    """Assign dense positive indices in first-occurrence order, preserving empty rows."""
    if len({article.source for article in articles if article.definitions}) < 2:
        sequence = count(1)
        return tuple(tuple(next(sequence) for _ in a.definitions) for a in articles)

    # Competing records from the same dictionary must compete together. In
    # particular, a duplicate cannot win simply because it appeared first.
    sources: dict[str, dict[int, Gloss]] = defaultdict(dict)
    owners: list[Article] = []
    for article in articles:
        for definition in article.definitions:
            sources[article.source][len(owners)] = describe(definition)
            owners.append(article)

    neighbours = [{i} for i in range(len(owners))]
    for left, right in combinations(sources.values(), 2):
        scores = {
            (i, j): value
            for (i, j), value in pair_scores(left, right, MODEL.weights).items()
            if _compatible(owners[i], owners[j])
        }
        for i, j in links(scores, MODEL.threshold):
            neighbours[i].add(j)
            neighbours[j].add(i)

    # Never infer A=C from A=B and B=C. When more than two sources contribute,
    # all members must agree on the complete set of mutually matching records.
    indices: dict[int, int] = {}
    flat = []
    for i, group in enumerate(neighbours):
        key = min(group) if all(neighbours[j] == group for j in group) else i
        flat.append(indices.setdefault(key, len(indices) + 1))
    ids = iter(flat)
    return tuple(tuple(next(ids) for _ in article.definitions) for article in articles)
