from src.modules.search.external import VerbumArticle
from src.modules.search.projections import translate_entries
from tests.verbum_support import load_article


def test_translation_keeps_header_grammar_and_bilingual_examples() -> None:
    dog, museum, homonym, verb = (
        translate_entries(load_article(name))[0]
        for name in ("rbs_inline_senses", "rbs_header_translation", "rbs_homonym", "rbs_phrases")
    )
    assert dog.grammar == "ж."
    assert dog.homonym is None
    assert [sense.number for sense in dog.translations] == [1, 2]
    assert dog.translations[0].text == "прям., перен. саба́ка, -кі м.;"
    assert dog.translations[0].examples == [
        "поро́дистая соба́ка паро́дзісты саба́ка;",
        "охо́тничья соба́ка паляўні́чы саба́ка;",
    ]
    assert dog.translations[1].text == "(спец. символ) сліма́к, -ка́ м.;"
    assert len(dog.phrases) == 9
    assert museum.grammar is None
    assert museum.translations[0].number is None
    assert museum.translations[0].text == "дом-музе́й, род. до́ма-музе́я м."
    assert homonym.homonym == "I"
    assert homonym.grammar == "несов."
    assert len(homonym.translations) == 2
    assert verb.grammar == "несов., в разн. знач."
    assert verb.translations[0].text == "быць;"
    assert "(чему) быць (чаму)" in verb.translations[0].examples[0]
    assert verb.phrases[0].startswith("будь, что буде́т")


def test_one_article_can_project_multiple_homonyms() -> None:
    article = VerbumArticle(
        ID="opaque",
        DictionaryID="rbs10",
        Content=(
            '<p><b class="hw">лук</b><sup>I</sup> цыбуля</p>'
            '<p><b class="hw">лук</b><sup>II</sup> <b>1.</b> лук</p>'
        ),
    )
    first, second = translate_entries(article)
    assert first.source == second.source
    assert first.source.article_id == "opaque"
    assert [first.homonym, second.homonym] == ["I", "II"]
    assert second.translations[0].number == 1


def test_translation_handles_wrapped_headword_homonym_and_sense_numbers() -> None:
    article = VerbumArticle(
        ID="wrapped",
        DictionaryID="rbs10",
        Content=(
            '<p><span><b class="hw">слово</b><sup>I</sup></span> пераклад;</p>'
            "<p><span><b>1.</b></span> першы;</p>"
            '<p class="ms-3"><span><b>2.</b></span> прыклад</p>'
            "<p><span><b>2.</b></span> другі.</p>"
        ),
    )
    entry = translate_entries(article)[0]
    assert entry.word == "слово"
    assert entry.homonym == "I"
    assert [(sense.number, sense.text) for sense in entry.translations] == [
        (None, "пераклад;"),
        (1, "першы;"),
        (2, "другі."),
    ]
    assert entry.translations[1].examples == ["2. прыклад"]


def test_header_with_only_grammar_and_punctuation_has_no_translation() -> None:
    article = VerbumArticle(
        ID="grammar",
        DictionaryID="rbs10",
        Content='<p><b class="hw">слово</b><sup>I</sup> <i>несов.</i>;</p>',
    )
    entry = translate_entries(article)[0]
    assert entry.homonym == "I"
    assert entry.grammar == "несов.;"
    assert entry.translations == []
