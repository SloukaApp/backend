"""Retrain locally with uv run python -m src.importer.matching.train var/dictionary --check.

The two dictionaries often follow the same ordering. Same-position pairs in
equal-sized, unambiguous articles give weak positives, all off-diagonals give
weak negatives. This heuristic is never used as ground truth for evaluation.
The alignment rules handle references and conflicting qualifiers separately.
Grouped results compare the checked-in model's pair links with the final
sense groups after matching the same two dictionaries by headword.
The held-out sets in labels.tsv were annotated by an agent from the two glosses
without model predictions. They are not an estimate from a random sample of
dictionary traffic or a human-adjudicated benchmark.
"""

import argparse
import hashlib
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from math import exp, inf, sqrt, sumprod
from pathlib import Path
from random import Random

from src.importer.matching.classifier import MODEL, Model
from src.importer.matching.features import Features, Gloss, describe, features
from src.importer.matching.senses import Scores, align_senses, links, pair_scores
from src.importer.matching.words import match_words
from src.modules.dictionaries.dto import Article
from src.modules.dictionaries.normalization import accented_key, lookup_key

type Corpus = dict[str, list[Article]]
type Pairs = set[tuple[int, int]]
type Case = tuple[Scores, Pairs]


def fold(lemma: str) -> int:
    """0..7 train, 8 validation, 9 test. Group spelling and stress variants."""
    digest = hashlib.sha256(lookup_key(lemma).encode()).digest()
    return int.from_bytes(digest[:4]) % 10


def _group(articles: Iterable[Article]) -> Corpus:
    result: Corpus = defaultdict(list)
    for article in articles:
        result[lookup_key(article.lemma)].append(article)
    return result


def _describe(article: Article) -> dict[int, Gloss]:
    return {i: describe(definition) for i, definition in enumerate(article.definitions)}


def weak_examples(old: Corpus, new: Corpus) -> Iterator[tuple[str, Features, bool]]:
    for key in sorted(old.keys() & new.keys()):
        if fold(key) >= 8 or len(old[key]) != 1 or len(new[key]) != 1:
            continue
        a, b = old[key][0], new[key][0]
        if accented_key(a.lemma) != accented_key(b.lemma):
            continue
        if len(a.definitions) != len(b.definitions):
            continue
        x, y = _describe(a), _describe(b)
        for i, left in x.items():
            for j, right in y.items():
                if (
                    not (left.restricted or right.restricted)
                    and left.qualifiers == right.qualifiers
                ):
                    yield key, features(left, right), i == j


def fit(examples: list[tuple[Features, bool]]) -> Features:
    """Regularized logistic regression with seeded stochastic gradient descent."""
    if not examples or len({label for _, label in examples}) != 2:
        raise ValueError("Training requires both positive and negative weak pairs")
    examples = examples.copy()
    rng = Random(2)
    weights = [0.0] * len(Features._fields)
    for epoch in range(16):
        rng.shuffle(examples)
        rate = 0.1 / (epoch + 1)
        for vector, label in examples:
            residual = label - 1.0 / (1.0 + exp(-sumprod(weights, vector)))
            for i, value in enumerate(vector):
                weights[i] += rate * (residual * value - 0.0001 * weights[i])
    return Features(*(round(weight, 6) for weight in weights))


def read_labels() -> dict[str, tuple[str, int]]:
    """Each digit maps an old primary sense to a new 1-based sense (0 = abstain)."""
    result: dict[str, tuple[str, int]] = {}
    for line in Path(__file__).with_name("labels.tsv").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        key, mapping, count = line.split("\t")
        if key in result or key != lookup_key(key) or fold(key) < 8:
            raise ValueError(f"Invalid hold-out lemma {key}")
        result[key] = mapping, int(count)
    return result


def annotated(
    old: Corpus, new: Corpus, weights: Features, labels: dict[str, tuple[str, int]], bucket: int
) -> dict[str, Case]:
    result = {}
    for key, (mapping, count) in labels.items():
        if fold(key) != bucket:
            continue
        if len(old.get(key, [])) != 1 or len(new.get(key, [])) != 1:
            raise ValueError(f"Recheck article multiplicity for {key}")
        x, y = _describe(old[key][0]), _describe(new[key][0])
        if len(x) != len(mapping) or len(y) != count:
            raise ValueError(f"Recheck sense boundaries for {key}")
        expected = {(i, int(j) - 1) for i, j in enumerate(mapping) if j != "0"}
        if len({j for _, j in expected}) != len(expected) or any(j not in y for _, j in expected):
            raise ValueError(f"Invalid annotation for {key}")
        result[key] = pair_scores(x, y, weights), expected
    return result


@dataclass
class Metrics:
    true: int = 0
    false: int = 0
    missed: int = 0
    linked_lemmas: int = 0
    erroneous_lemmas: int = 0

    def add(self, predicted: Pairs, expected: Pairs) -> None:
        errors = predicted - expected
        self.true += len(predicted & expected)
        self.false += len(errors)
        self.missed += len(expected - predicted)
        self.linked_lemmas += bool(predicted)
        self.erroneous_lemmas += bool(errors)

    def report(self) -> str:
        precision = self.true / max(1, self.true + self.false)
        recall = self.true / max(1, self.true + self.missed)
        # Pairs inside one lemma are dependent. Report uncertainty at lemma
        # level for the fraction of linked lemmas with no false merge.
        n = self.linked_lemmas
        interval = "n/a"
        if n:
            z = 1.96
            p = 1 - self.erroneous_lemmas / n
            center = p + z**2 / (2 * n)
            half = z * sqrt((p * (1 - p) + z**2 / (4 * n)) / n)
            scale = 1 + z**2 / n
            interval = f"{(center - half) / scale:.2%}..{(center + half) / scale:.2%}"
        return (
            f"TP={self.true} FP={self.false} FN={self.missed} "
            f"precision={precision:.2%} recall={recall:.2%} "
            f"clean linked lemmas={n - self.erroneous_lemmas}/{n} (Wilson 95% {interval})"
        )


def evaluate(cases: dict[str, Case], threshold: float) -> Metrics:
    metrics = Metrics()
    for scores, expected in cases.values():
        metrics.add(links(scores, threshold), expected)
    return metrics


def _grouped_pairs(old: Article, new: Article) -> Pairs:
    for word in match_words((old, new), (), align_senses):
        # Indices are local to one word. Its articles are sorted by source,
        # whereas annotations always run from the old dictionary to the new.
        if len(word.articles) != 2:
            continue
        rows = {
            article.source: row
            for article, row in zip(word.articles, word.sense_indices, strict=True)
        }
        return {
            (i, j)
            for i, left in enumerate(rows[old.source])
            for j, right in enumerate(rows[new.source])
            if left == right
        }
    return set()


def evaluate_grouping(old: Corpus, new: Corpus, cases: dict[str, Case]) -> tuple[Metrics, int]:
    """Compare final groups to labels and count lemmas changed from checked-in pair links."""
    metrics = Metrics()
    changed = 0
    for key, (scores, expected) in cases.items():
        predicted = _grouped_pairs(old[key][0], new[key][0])
        metrics.add(predicted, expected)
        changed += predicted != links(scores, MODEL.threshold)
    return metrics, changed


def calibrate(validation: dict[str, Case]) -> float:
    """Most links without extra validation errors, subject to a minimum logit."""
    if not validation:
        raise ValueError("Missing validation cases")
    baseline = evaluate(validation, inf)
    for step in range(4, 21):
        threshold = step / 2
        if evaluate(validation, threshold).false == baseline.false:
            return threshold
    return inf


def _coverage(old: Corpus, new: Corpus, model: Model) -> None:
    # Score *all* overlapping article pairs including ambiguous headwords.
    # This measures candidate volume, not accuracy or the final word join.
    common = sorted(old.keys() & new.keys())
    pairs = exact = accepted = 0
    for key in common:
        for a in old[key]:
            for b in new[key]:
                pairs += len(a.definitions) * len(b.definitions)
                scores = pair_scores(_describe(a), _describe(b), model.weights)
                exact += len(links(scores, inf))
                accepted += len(links(scores, model.threshold))
    print(
        f"Shared keys={len(common)} candidate pairs={pairs} "
        f"rule links={exact} additional classifier links={accepted - exact} "
        f"unlinked pairs={pairs - accepted}"
    )


def train(tsbm: Iterable[Article], tsblm2022: Iterable[Article]) -> Model:
    old, new = _group(tsbm), _group(tsblm2022)
    for source, records in (("tsbm", old), ("tsblm2022", new)):
        definitions = sum(len(a.definitions) for group in records.values() for a in group)
        print(
            f"{source} articles={sum(map(len, records.values()))} definitions={definitions} "
            f"normalized keys={len(records)}"
        )
    keys = set()
    examples = []
    for key, vector, label in weak_examples(old, new):
        keys.add(key)
        examples.append((vector, label))
    positive = sum(label for _, label in examples)
    print(
        f"Weak training lemmas={len(keys)} pairs={len(examples)} "
        f"positive={positive} negative={len(examples) - positive}"
    )
    weights = fit(examples)
    labels = read_labels()
    validation = annotated(old, new, weights, labels, 8)
    model = Model(weights, calibrate(validation))
    print(model)
    for tag, bucket in (("Validation", 8), ("Test", 9)):
        cases = validation if bucket == 8 else annotated(old, new, weights, labels, bucket)
        pairs = sum(len(labels[key][0]) * labels[key][1] for key in cases)
        print(f"{tag} lemmas={len(cases)} pairs={pairs}")
        print("Rules", evaluate(cases, inf).report())
        print("Combined", evaluate(cases, model.threshold).report())
        # align_senses uses MODEL even if this training run did not reproduce it.
        if model != MODEL:
            cases = annotated(old, new, MODEL.weights, labels, bucket)
            print("Combined (checked-in)", evaluate(cases, MODEL.threshold).report())
        grouped, changed = evaluate_grouping(old, new, cases)
        print(
            "Grouped (checked-in)",
            grouped.report(),
            f"changed lemmas vs checked-in pairs={changed}",
        )
    _coverage(old, new, model)
    return model


def main() -> None:
    from src.importer.parsers.articles import iter_articles

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Local dictionary inputs or slouniki checkout")
    parser.add_argument("--check", action="store_true", help="Fail on a different fitted model")
    args = parser.parse_args()
    root: Path = args.root

    def read(source: str, abbreviations: str) -> Iterator[Article]:
        path = root / f"{source}.html"
        if not path.is_file():
            path = root / source / path.name
        labels = path.with_name(abbreviations)
        return iter_articles(source, path, labels if labels.is_file() else None)

    fitted = train(read("tsbm", "tsbm_abrv.dsl"), read("tsblm2022", "tsblm2022_abbr.txt"))
    if args.check and fitted != MODEL:
        parser.error("The fitted model differs from the checked-in weights or threshold")


if __name__ == "__main__":
    main()
