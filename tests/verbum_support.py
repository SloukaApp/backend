from pathlib import Path

from src.modules.search.external import VerbumArticle

_FIXTURES = Path(__file__).parent / "fixtures" / "verbum"


def load_article(name: str) -> VerbumArticle:
    return VerbumArticle.model_validate_json((_FIXTURES / f"{name}.json").read_bytes())
