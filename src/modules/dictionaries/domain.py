import hashlib
from collections.abc import Set

from src.modules.dictionaries.dto import ReleaseInput, WordInput
from src.modules.dictionaries.errors import InvalidReleaseError
from src.modules.dictionaries.normalization import lookup_key

GRAMMAR_SOURCE = "grammardb"


def fingerprint(data: ReleaseInput) -> str:
    sources = tuple(sorted(data.sources, key=lambda source: source.code))
    if not data.compiler_version.strip() or not sources:
        raise InvalidReleaseError("Missing compiler version or sources")
    if len({source.code for source in sources}) != len(sources):
        raise InvalidReleaseError("Duplicate source")
    for source in sources:
        metadata = (source.code, source.version, source.checksum, source.attribution)
        if source.record_count <= 0 or not all(value.strip() for value in metadata):
            raise InvalidReleaseError("Incomplete source metadata")

    manifest = ReleaseInput(compiler_version=data.compiler_version, sources=sources)
    return hashlib.sha256(manifest.model_dump_json().encode()).hexdigest()


def checked_key(spelling: str) -> str:
    key = lookup_key(spelling)
    if not key:
        raise InvalidReleaseError("Empty dictionary key")
    return key


def validate_word(word: WordInput, sources: Set[str]) -> None:
    if not word.identity.strip() or not (word.paradigms or word.articles):
        raise InvalidReleaseError("Missing word identity or records")
    if word.paradigms and GRAMMAR_SOURCE not in sources:
        raise InvalidReleaseError("Undeclared morphology source")
    if any(a.source not in sources or a.source == GRAMMAR_SOURCE for a in word.articles):
        raise InvalidReleaseError("Invalid article source")
    if any(not record.locator.strip() for record in word.paradigms + word.articles):
        raise InvalidReleaseError("Missing source locator")

    if not word.sense_indices and not any(a.definitions for a in word.articles):
        return
    if len(word.articles) != len(word.sense_indices):
        raise InvalidReleaseError("Missing or extra article sense mappings")
    for article, indices in zip(word.articles, word.sense_indices, strict=True):
        if len(indices) != len(article.definitions) or any(index < 1 for index in indices):
            raise InvalidReleaseError("Invalid definition sense mapping")
