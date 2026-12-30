"""Interpret Russian–Belarusian Verbum articles."""

from src.modules.search.external import VerbumArticle
from src.modules.search.parser.html import entry_roots
from src.modules.search.parser.translations import TranslationEntry, parse_translation

PARSER_VERSION = "9"
DICTIONARY_NAMES = {"rbs10": "Руска-беларускі слоўнік"}


def parse_translations(article: VerbumArticle) -> list[TranslationEntry]:
    return [parse_translation(root) for root in entry_roots(article.Content)]
