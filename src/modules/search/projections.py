from src.modules.search.dto import Source, TranslateEntry, Translation
from src.modules.search.external import VerbumArticle
from src.modules.search.parser import DICTIONARY_NAMES, parse_translations
from src.modules.search.parser.content import Example, Note


def translate_entries(article: VerbumArticle) -> list[TranslateEntry]:
    source = Source(
        dictionary_id=article.DictionaryID,
        dictionary_name=DICTIONARY_NAMES[article.DictionaryID],
        article_id=article.ID,
    )
    return [
        TranslateEntry(
            word=entry.headwords.word,
            source=source,
            alternative_words=entry.headwords.alternatives,
            homonym=entry.homonym,
            grammar="\n".join(part.text for part in entry.grammar) or None,
            phrases=[part.text for part in entry.phrases],
            translations=[
                Translation(
                    number=sense.number,
                    text="\n".join(
                        part.text for part in sense.parts if not isinstance(part, (Example, Note))
                    ),
                    examples=[part.text for part in sense.parts if isinstance(part, Example)],
                )
                for sense in entry.translations
            ],
        )
        for entry in parse_translations(article)
    ]
