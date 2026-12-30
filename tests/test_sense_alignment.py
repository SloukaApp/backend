from math import inf

import pytest

from src.importer.matching.classifier import MODEL, score
from src.importer.matching.features import describe, features
from src.importer.matching.senses import align_senses, links
from src.importer.matching.train import calibrate, evaluate, fit, fold, read_labels, weak_examples
from src.modules.dictionaries.dto import Article, Definition, Example
from src.modules.dictionaries.normalization import lookup_key


def article(source: str, *definitions: str | Definition, lemma: str = "сло́ва") -> Article:
    return Article(
        source=source,
        locator=source,
        lemma=lemma,
        definitions=tuple(
            Definition(text=item) if isinstance(item, str) else item for item in definitions
        ),
    )


def test_rows_preserve_order_empty_articles_and_singletons() -> None:
    empty = article("synonyms")
    first = article("old", "Першае.", "Другое.", "Трэцяе.")
    second = article("new", "Трэцяе.", "Першае.", "Чацвёртае.")
    assert align_senses(()) == ()
    assert align_senses((empty, first, empty)) == ((), (1, 2, 3), ())
    assert align_senses((first, empty, second)) == ((1, 2, 3), (), (3, 1, 4))
    assert align_senses((second, first)) == ((1, 2, 3), (2, 4, 1))


def test_normalization_keeps_the_dto_and_belarusian_distinctions() -> None:
    first = article("a", "Аб’е́кт увагі.", "Лук.", "Й.", "Дом для каго‑н.")
    other = article("b", "АБʼЕКТ   увагі", "Лўк.", "І.", "Дом для каго-н.")
    assert align_senses((first, other)) == ((1, 2, 3, 4), (1, 5, 6, 4))
    assert first.definitions[0].text == "Аб’е́кт увагі."


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Тэмпература −10 °С.", "Тэмпература +10 °С."),
        ("Тэмпература -10 °С.", "Тэмпература 10 °С."),
        ("Тэмпература +10 °С.", "Тэмпература 10 °С."),
        ("Даўжыня 1,5 м.", "Даўжыня 1/5 м."),
        ("Даўжыня 1.5 м.", "Даўжыня 1 5 м."),
        ("Даўжыня 1 / 5 м.", "Даўжыня 1 / 2 м."),
        ("Павелічэнне на 10 %.", "Павелічэнне на 10."),
        ("Шырыня праезду каля ½ м.", "Шырыня праезду каля ¼ м."),
    ],
)
def test_numeric_differences_prevent_alignment(first: str, second: str) -> None:
    assert align_senses((article("a", first), article("b", second))) == ((1,), (2,))


def test_numeric_matches_survive_typography_and_competing_values() -> None:
    old = article("a", "Тэмпература −10 °С.", "Тэмпература +10 °С.", "1,5 м.", "1/5 м.")
    new = article("b", "1 / 5 м", "ТЭМПЕРАТУРА -10 °С", "1,5  м", "Тэмпература +10 °С.")
    assert align_senses((old, new)) == ((1, 2, 3, 4), (4, 1, 3, 2))


def test_only_a_slash_between_numbers_belongs_to_the_primary_sense() -> None:
    old = article("a", "Адлегласць / 1,5 м.", "Доля 1⁄5 / у знач. наз.")
    new = article("b", "Адлегласць.", "Доля 1 / 5.")
    assert align_senses((old, new)) == ((1, 2), (1, 2))


def test_reference_sense_number_and_homonym_ordinal_are_independent() -> None:
    def reference(sense: int, homonym: str | None) -> Definition:
        return Definition(
            text=f"Тое, што і латак (у {sense} знач.).",
            reference="лата́к",
            reference_number=homonym,
        )

    old = article("tsbm", reference(1, "2"), lemma="лато́к")
    new = article(
        "tsblm2022",
        reference(2, "2"),
        reference(1, "1"),
        reference(1, None),
        reference(1, "2"),
        lemma="лато́к",
    )
    assert align_senses((old, new)) == ((1,), (2, 3, 4, 1))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Тое, што і латак (у 1 знач.).", "Тое, што і латак (у 2 знач.)."),
        ("Тое, што і латак (у 1 знач.).", "Тое, што і латак."),
        ("Тое, што і латак (у 1, 2 знач.).", "Тое, што і латак (у 1, 3 знач.)."),
        ("гл. выжаць¹.", "гл. выжаць²."),
        ("гл. за́мак.", "гл. зама́к."),
        ("Тое, што і кароткая жолабная труба.", "Тое, што і кароткая жолабная канава."),
        ("Які робіцца цёплым і мяккім.", "Які не робіцца цёплым і мяккім."),
        ("Кароткі і задзёрты (пра нос).", "З кароткім і задзёртым носам."),
        ("Тонкі і доўгі (пра нос).", "Тонкі і доўгі (пра хвост)."),
        ("Кароткі, цвёрды гук.", "перан. Кароткі, цвёрды гук."),
        ("// Спявак з такім голасам.", "Спявак з такім голасам."),
        ("", ""),
    ],
)
def test_never_infer_from_conflicting_or_missing_evidence(first: str, second: str) -> None:
    assert align_senses((article("a", first), article("b", second))) == ((1,), (2,))


def test_equivalent_cross_references_with_and_without_structured_metadata() -> None:
    old = article("a", "Незак. да замовіць.", "Тое, што і латак 1 (у 2 знач.).")
    new = article(
        "b",
        Definition(text="гл. латак¹ (у 2 знач.).", reference="латак", reference_number="1"),
        Definition(text="гл. замовіць.", reference="замовіць"),
    )
    assert align_senses((old, new)) == ((1, 2), (2, 1))


def test_no_matches_from_numbers_examples_or_secondary_senses() -> None:
    shared = Example(text="Яркая зорка на небе.")
    old = article(
        "a",
        Definition(
            text="Нябеснае цела. // Вядомы чалавек.",
            number="1",
            examples=(shared,),
        ),
    )
    new = article(
        "b",
        Definition(text="Вядомы чалавек.", number="1", examples=(shared,)),
        Definition(text="Нябеснае цела.", number="2"),
    )
    assert align_senses((old, new)) == ((1,), (2, 1))


def test_qualifiers_and_secondary_usage_are_attached_to_the_correct_head() -> None:
    old = article(
        "tsbm",
        "Кароткі і задзёрты (пра нос).",
        "З кароткім і задзёртым носам. / у знач. наз.",
        lemma="курно́сы",
    )
    new = article(
        "tsblm2022",
        "З кароткім і задзёртым носам.",
        "Кароткі і задзёрты (пра нос).",
        lemma="курно́сы",
    )
    assert align_senses((old, new)) == ((1, 2), (2, 1))
    plain = article("a", "Востры розум.")
    assert align_senses(
        (plain, article("b", Definition(text="Востры розум.", labels=("перан.",))))
    ) == ((1,), (2,))
    assert align_senses(
        (plain, article("b", Definition(text="Востры розум.", notes=("пра чалавека",))))
    ) == ((1,), (2,))


def test_classifier_adds_a_reworded_match_without_absorbing_the_singer() -> None:
    old = article(
        "tsbm",
        "Мужчынскі голас паміж басам і тэнарам. // Спявак з такім голасам.",
        "Духавы ці струнны музычны інструмент нізкага дыяпазону і тэмбру.",
        lemma="барыто́н",
    )
    new = article(
        "tsblm2022",
        "-у. Мужчынскі голас паміж басам і тэнарам.",
        "-а. Спявак з такім голасам.",
        "-а. Духавы ці струнны музычны інструмент сярэдняга рэгістра і тэмбру.",
        lemma="барыто́н",
    )
    value = score(describe(old.definitions[1]), describe(new.definitions[2]), MODEL.weights)
    assert value is not None
    assert MODEL.threshold <= value < inf
    assert align_senses((old, new)) == ((1, 2), (1, 3, 2))
    # The offline parser emits // as a separate row with the same source number.
    split = article(
        "tsbm",
        Definition(text="Мужчынскі голас паміж басам і тэнарам.", number="1"),
        Definition(text="Спявак з такім голасам.", number="1"),
        old.definitions[1],
        lemma="барыто́н",
    )
    assert align_senses((split, new)) == ((1, 2, 3), (1, 2, 3))


def test_mutual_winner_requires_margin_and_no_tied_exact_matches() -> None:
    assert links({(0, 0): 2.5, (0, 1): 1.9}, 2.0) == set()
    assert links({(0, 0): 2.5, (1, 0): 1.9}, 2.0) == set()
    assert links({(0, 0): 2.5, (1, 0): 1.2}, 2.0) == {(0, 0)}
    x = article("a", "Супадзенне.")
    y = article("b", "Супадзенне.", "Супадзенне.")
    assert align_senses((x, y)) == ((1,), (2, 3))
    assert align_senses((x, x, article("b", "Супадзенне."))) == ((1,), (2,), (3,))


def test_matching_is_cross_source_and_does_not_chain_ambiguous_groups() -> None:
    a = article("a", "Збудаванне.", lemma="за́мак")
    b = article("b", "Збудаванне.", lemma="замак")
    c = article("c", "Збудаванне.", lemma="зама́к")
    assert align_senses((a, b, c)) == ((1,), (2,), (3,))
    assert align_senses((a, b, a.model_copy(update={"source": "c"}))) == ((1,), (1,), (1,))
    assert align_senses((a, a)) == ((1,), (2,))
    assert align_senses(
        (a.model_copy(update={"homonym": "1"}), b.model_copy(update={"homonym": "2"}))
    ) == ((1,), (2,))


def test_training_excludes_held_out_lemmas_and_never_uses_position_as_a_feature() -> None:
    assert fold("Аб’е́кт") == fold("аб'ект")
    samples = ["выраз", "сло́ва", "апостраф", "натарыус"]
    records = {
        lookup_key(w): [article("a", "Сіні колер.", "Зялёны ліст.", lemma=w)] for w in samples
    }
    held_out = {key: values for key, values in records.items() if fold(key) >= 8}
    assert {fold(key) for key in held_out} == {8, 9}
    assert list(weak_examples(held_out, held_out)) == []
    cases = [(x, y) for _, x, y in weak_examples(records, records)]
    assert {label for _, label in cases} == {True, False}
    assert fit(cases) == fit(cases)
    x = describe(Definition(text="Сіні колер.", number="1"))
    y = describe(Definition(text="Зялёны ліст.", number="2"))
    assert features(x, y) == features(y, x)
    assert x == describe(Definition(text="Сіні колер.", number="4"))


def test_held_out_lemmas_and_pair_counts_are_fixed() -> None:
    labels = read_labels()
    for bucket, size, pairs, positives in ((8, 95, 499, 154), (9, 194, 1169, 332)):
        rows = [row for key, row in labels.items() if fold(key) == bucket]
        assert len(rows) == size
        assert sum(len(mapping) * count for mapping, count in rows) == pairs
        assert sum(digit != "0" for mapping, _ in rows for digit in mapping) == positives
        for mapping, count in rows:
            matches = [int(digit) for digit in mapping if digit != "0"]
            assert len(matches) == len(set(matches))
            assert all(1 <= index <= count for index in matches)


def test_validation_selection_and_lemma_metrics() -> None:
    cases = {"a": ({(0, 1): 3.1}, {(0, 1)}), "b": ({(0, 0): 2.1}, {(1, 1)})}
    assert calibrate(cases) == 2.5
    metrics = evaluate(cases, 2.5)
    assert (metrics.true, metrics.false, metrics.missed, metrics.linked_lemmas) == (1, 0, 1, 1)
    assert "Wilson" in metrics.report()
    with pytest.raises(ValueError, match="positive and negative"):
        fit([])
