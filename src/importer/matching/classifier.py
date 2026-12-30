"""Offline inference. Only literal matches can bypass the learned threshold."""

from math import inf, sumprod
from typing import NamedTuple

from src.importer.matching.features import Features, Gloss, features


class Model(NamedTuple):
    weights: Features
    threshold: float


# Rebuild with uv run python -m src.importer.matching.train var/dictionary --check.
MODEL = Model(
    weights=Features(
        intercept=-2.106805,
        exact_words=0.941221,
        common_stems=0.824872,
        character_overlap=2.874021,
        first_stem=0.391103,
        shared_count=1.524841,
    ),
    threshold=2.0,
)


def score(a: Gloss, b: Gloss, weights: Features) -> float | None:
    """Return a ranking score, not a calibrated probability of correctness."""
    if a.qualifiers != b.qualifiers or a.reference != b.reference:
        return None
    if a.text and a.text == b.text:
        return inf
    kinds = {a.text, b.text}
    if (
        a.reference
        and a.reference.target
        and "гл" in kinds
        and kinds <= {"гл", "незак да", "зак да", "тое што і"}
    ):
        return inf
    if a.restricted or b.restricted or len(a.stems & b.stems) < 2:
        return None
    return sumprod(features(a, b), weights)
