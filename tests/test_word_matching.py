from collections.abc import Iterable, Iterator

import pytest

from src.importer.matching.words import match_words
from src.modules.dictionaries.dto import Article, Definition, Form, Paradigm, Synonym, WordInput
from src.modules.dictionaries.normalization import lookup_key


def _align(articles: tuple[Article, ...]) -> tuple[tuple[int, ...], ...]:
    return tuple(tuple(range(1, len(a.definitions) + 1)) for a in articles)


def _match(articles: Iterable[Article] = (), paradigms: Iterable[Paradigm] = ()) -> list[WordInput]:
    result = list(
        match_words(
            sorted(articles, key=lambda a: lookup_key(a.lemma)),
            sorted(paradigms, key=lambda p: lookup_key(p.lemma)),
            _align,
        )
    )
    assert len(result) == len({w.identity for w in result})
    return result


def _grammar(lemma: str, pos: str, *forms: tuple[str, str]) -> Paradigm:
    return Paradigm(
        locator=f"{lemma}-{pos}",
        lemma=lemma,
        part_of_speech=pos,
        tag=pos[0],
        forms=tuple(Form(spelling=text, tag=tag) for text, tag in forms),
    )


def _by_form(words: list[WordInput], query: str) -> set[tuple[str, str | None]]:
    return {
        (w.lemma, w.homonym)
        for w in words
        if any(lookup_key(form.spelling) == query for p in w.paradigms for form in p.forms)
    }


def test_unambiguous_sources_keep_groups_readings_and_alignment_order() -> None:
    first = Article(
        source="tsblm2022",
        locator="42",
        lemma="саба́ка",
        part_of_speech="NOUN",
        definitions=(Definition(text="A"), Definition(text="B")),
    )
    second = Article(
        source="tsbm", locator="7", lemma="саба́ка", definitions=(Definition(text="C"),)
    )
    groups = ((Synonym(spelling="пёс"),), (Synonym(spelling="ганчак", label="паляўнічы"),))
    synonyms = Article(source="klyshka", locator="8", lemma="сабака", synonyms=groups)
    dog = _grammar("саба́ка", "NOUN", ("саба́камі", "IP"))

    def align(articles: tuple[Article, ...]) -> tuple[tuple[int, ...], ...]:
        assert articles == (first, second, synonyms)
        return ((1, 2), (2,), ())

    (word,) = match_words([synonyms, second, first], [dog], align)
    assert _by_form([word], "сабакамі") == {("саба́ка", None)}
    assert word.articles == (first, second, synonyms)
    assert word.articles[-1].synonyms == groups
    assert word.sense_indices == ((1, 2), (2,), ())
    assert word.paradigms == (dog,)


def test_ambiguous_stress_keeps_all_readings_without_assigning_unmarked_synonyms() -> None:
    grammar = [
        _grammar("ма́ра", "NOUN", ("ма́ры", "NP")),
        _grammar("мара́", "NOUN", ("мары́", "GS")),
        _grammar("ма́рыць", "VERB", ("мар", "I2S")),
        _grammar("мары́ць", "VERB", ("мары́", "I2S")),
    ]
    articles = [Article(source="tsbm", locator=p.locator, lemma=p.lemma) for p in grammar]
    synonyms = Article(
        source="klyshka", locator="1", lemma="марыць", synonyms=((Synonym(spelling="мроіць"),),)
    )
    words = _match([*articles, synonyms], grammar)
    assert _by_form(words, "мары") == {("ма́ра", None), ("мара́", None), ("мары́ць", None)}
    assert _by_form(words, "мар") == {("ма́рыць", None)}
    (unassigned,) = (w for w in words if synonyms in w.articles)
    assert unassigned.articles == (synonyms,)
    assert not unassigned.paradigms
    assert len(words) == 5


def test_numbered_homonyms_share_a_compatible_paradigm_without_merging() -> None:
    articles = [
        Article(source=source, locator=number, lemma="каса́", homonym=number)
        for source, numbers in (("tsblm2022", "¹²³⁴"), ("tsbm", "4321"))
        for number in numbers
    ]
    articles.append(Article(source="tsbm", locator="5", lemma="ка́са"))
    grammar = [
        _grammar("каса́", "NOUN", ("ко́сы", "NP"), ("ко́сы", "AP")),
        _grammar("ка́са", "NOUN", ("ка́сы", "NP")),
        _grammar("ко́сы", "ADJ", ("ко́сы", "NSM")),
    ]
    words = _match(articles, grammar)
    assert _by_form(words, "косы") == {("ко́сы", None), *(("каса́", n) for n in "1234")}
    assert _by_form(words, "касы") == {("ка́са", None)}
    assert len(words) == 6
    for word in words:
        if word.homonym:
            assert len(word.articles) == 2
            assert word.paradigms == (grammar[0],)
            assert word.part_of_speech == "NOUN"
    assert words == _match(reversed(articles), reversed(grammar))


@pytest.mark.parametrize("numbered", ["tsblm2022", "tsbm"])
def test_unnumbered_article_is_not_arbitrarily_matched_to_a_homonym(numbered: str) -> None:
    other = "tsbm" if numbered == "tsblm2022" else "tsblm2022"
    articles = [Article(source=numbered, locator=n, lemma="ключ", homonym=n) for n in ("1", "2")]
    articles.append(Article(source=other, locator="1", lemma="ключ"))
    words = _match(articles)
    assert {w.articles for w in words} == {(a,) for a in articles}
    assert all(not w.paradigms for w in words)


def test_proper_name_is_separate_even_with_the_same_noun_tag() -> None:
    birch = Article(source="tsbm", locator="1", lemma="бяро́за", part_of_speech="NOUN")
    tree = _grammar("бяро́за", "NOUN")
    city = _grammar("Бяро́за", "NOUN")
    words = _match([birch], [tree, city])
    assert {w.lemma: (w.articles, w.paradigms) for w in words} == {
        "бяро́за": ((birch,), (tree,)),
        "Бяро́за": ((), (city,)),
    }


def test_pos_constraints_prevent_incompatible_matches_and_preserve_ambiguous_forms() -> None:
    noun = Article(source="tsbm", locator="1", lemma="ву́сны", part_of_speech="noun")
    adjective = Article(source="tsblm2022", locator="2", lemma="ву́сны", part_of_speech="ADJ")
    grammar = [_grammar("ву́сны", "NOUN"), _grammar("ву́сны", "ADJ")]
    words = _match([noun, adjective], grammar)
    assert {w.part_of_speech: w.paradigms for w in words} == {
        "NOUN": (grammar[0],),
        "ADJ": (grammar[1],),
    }
    (ambiguous,) = _match([Article(source="tsbm", locator="3", lemma="ву́сны")], grammar)
    assert ambiguous.part_of_speech is None
    assert set(ambiguous.paradigms) == set(grammar)


def test_explicit_stress_variants_match_without_folding_other_letters_or_aliases() -> None:
    article = Article(source="tsbm", locator="1", lemma="за́мак", spellings=("замо́к", "зама́к"))
    other = Article(source="tsblm2022", locator="2", lemma="зама́к")
    variant = _grammar("зама́к", "NOUN")
    distinct = _grammar("замо́к", "NOUN")
    words = _match([article, other], [variant, distinct])
    assert len(words) == 2
    assert words[0].articles == (other, article)
    assert words[0].paradigms == (variant,)
    assert words[1].paradigms == (distinct,)
    assert words[0].articles[1].spellings == article.spellings


def test_grammar_only_readings_remain_independent_and_keep_original_spellings() -> None:
    city = Paradigm(
        locator="1038448",
        lemma="Мі́нск",
        tag="NPIINM1",
        part_of_speech="NOUN",
        spellings=("Ме́нск",),
        forms=(Form(spelling="Ме́нску", tag="LS", variant="b"),),
    )
    one = _grammar("све́т", "NOUN")
    two = one.model_copy(update={"locator": "another"})
    words = _match([], [city, one, two])
    assert {w.paradigms for w in words} == {(city,), (one,), (two,)}
    assert all(not w.articles and not w.sense_indices for w in words)
    assert words == _match([], [two, city, one])


def test_identity_survives_source_offsets_corrections_edits_and_unrelated_changes() -> None:
    article = Article(
        source="tsbm",
        locator="19",
        lemma="сло́ва",
        definitions=(Definition(text="A"),),
    )
    corrected = article.model_copy(
        update={
            "locator": "77",
            "definitions": (Definition(text="B"),),
            "grammar": "н.",
            "spellings": ("слова",),
        }
    )
    before = Article(source="tsbm", locator="2", lemma="а")
    after = Article(source="tsbm", locator="91", lemma="я")
    word = _grammar("сло́ва", "NOUN", ("сло́ва", "NS"), ("сло́ва", "GS"), ("сло́ва", "AS"))
    original = _match([before, article])[1]
    updated = _match([corrected, after], [word])[0]
    assert updated.identity == original.identity
    assert updated.articles == (corrected,)
    assert updated.paradigms == (word,)
    assert _by_form([updated], "слова") == {("сло́ва", None)}


def test_lexically_identical_articles_are_not_dropped_or_order_dependent() -> None:
    articles = [Article(source="tsbm", locator=i, lemma="бор") for i in ("23", "42")]
    words = _match(articles)
    assert [word.articles for word in words] == [(a,) for a in articles]
    assert words == _match(reversed(articles))


def test_first_word_does_not_consume_the_whole_corpus() -> None:
    def articles() -> Iterator[Article]:
        yield Article(source="tsbm", locator="1", lemma="а")
        yield Article(source="tsbm", locator="2", lemma="б")
        pytest.fail("read beyond the next headword")

    def paradigms() -> Iterator[Paradigm]:
        yield _grammar("а́", "NOUN")
        yield _grammar("бэ", "NOUN")
        pytest.fail("read beyond the next headword")

    first = next(match_words(articles(), paradigms(), _align))
    assert first.lemma == "а"
    assert first.paradigms == (_grammar("а́", "NOUN"),)


def test_unsorted_stream_is_rejected_before_creating_duplicate_words() -> None:
    articles = [Article(source="tsbm", locator=s, lemma=s) for s in ("б", "а")]
    with pytest.raises(ValueError, match="sorted"):
        list(match_words(articles, [], _align))
    with pytest.raises(ValueError, match="sorted"):
        list(match_words([], [_grammar("я", "PRON"), _grammar("а", "CCONJ")], _align))


def test_homonym_insertion_and_typographic_correction_keep_the_original_identity() -> None:
    original = Article(source="tsbm", locator="6", lemma="аб’е́кт", homonym="²")
    corrected = Article(source="tsbm", locator="7", lemma="аб'е́кт", homonym="2")
    other = Article(source="tsbm", locator="6", lemma="аб'е́кт", homonym="1")
    (before,) = _match([original])
    inserted, remaining = _match([other, corrected])
    assert inserted.identity != before.identity
    assert remaining.identity == before.identity
    assert remaining.lemma == corrected.lemma
    assert _match([corrected]) == [remaining]


def test_synonym_headword_can_join_a_unique_grammar_word_without_definitions() -> None:
    grammar = _grammar("ле́с", "NOUN", ("лясы́", "NP"))
    synonyms = Article(
        source="klyshka", locator="1", lemma="лес", synonyms=((Synonym(spelling="гай"),),)
    )
    (standalone,) = _match(paradigms=[grammar])
    (word,) = _match([synonyms], [grammar])
    assert word.identity == standalone.identity
    assert word.lemma == grammar.lemma
    assert word.articles == (synonyms,)
    assert word.paradigms == (grammar,)
