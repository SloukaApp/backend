import pytest

from src.importer.matching import train
from src.importer.matching.classifier import MODEL
from src.importer.matching.senses import align_senses
from src.importer.matching.words import match_words
from src.modules.dictionaries.dto import Article, Definition


def _article(source: str, lemma: str, *glosses: str, spellings: tuple[str, ...] = ()) -> Article:
    return Article(
        source=source,
        locator=lemma,
        lemma=lemma,
        spellings=spellings,
        definitions=tuple(Definition(text=text) for text in glosses),
    )


def test_spelling_joins_the_word_but_headword_stress_separates_the_senses() -> None:
    old = _article("tsbm", "за́мак", "Збудаванне.", spellings=("зама́к",))
    new = _article("tsblm2022", "зама́к", "Збудаванне.")
    (word,) = match_words((old, new), (), align_senses)
    assert word.sense_indices == ((1,), (2,))

    left, right = {"замак": [old]}, {"замак": [new]}
    cases = train.annotated(left, right, MODEL.weights, {"замак": ("1", 1)}, 8)
    assert train.evaluate(cases, MODEL.threshold) == train.Metrics(true=1, linked_lemmas=1)
    assert train.evaluate_grouping(left, right, cases) == (train.Metrics(missed=1), 1)


def test_group_indices_are_local_to_a_word_and_pairs_follow_annotation_order() -> None:
    old = {
        "кніга": [_article("tsbm", "Кніга", "Выданне.")],
        "груша": [_article("tsbm", "груша", "Плод.", "Дрэва.")],
    }
    new = {
        "кніга": [_article("tsblm2022", "кніга", "Выданне.")],
        "груша": [_article("tsblm2022", "груша", "Дрэва.", "Гатунак.", "Плод.")],
    }
    labels = {"кніга": ("0", 1), "груша": ("31", 3)}
    cases = train.annotated(old, new, MODEL.weights, labels, 9)
    assert train.evaluate(cases, MODEL.threshold) == train.Metrics(
        true=2, false=1, linked_lemmas=2, erroneous_lemmas=1
    )
    assert train.evaluate_grouping(old, new, cases) == (train.Metrics(true=2, linked_lemmas=1), 1)


@pytest.mark.parametrize("reproduced", [True, False])
def test_training_compares_grouping_to_the_same_model_on_each_fold(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], reproduced: bool
) -> None:
    def records(source: str, tree: str) -> list[Article]:
        return [
            _article(source, "слова", "Сіні колер.", "Зялёны ліст."),
            _article(source, "замак", "Збудаванне."),
            _article(source, "груша", tree),
        ]

    monkeypatch.setattr(train, "read_labels", lambda: {"замак": ("1", 1), "груша": ("1", 1)})
    if reproduced:
        monkeypatch.setattr(train, "fit", lambda examples: MODEL.weights)
    fitted = train.train(
        records("tsbm", "Пладовае дрэва."), records("tsblm2022", "Пладовае дрэва з кронай.")
    )
    assert (fitted == MODEL) is reproduced
    output = capsys.readouterr().out
    assert "Weak training lemmas=1 pairs=4" in output
    validation, test = output.split("Test lemmas=1 pairs=1")
    assert "Validation lemmas=1 pairs=1" in validation
    assert "Rules TP=1 FP=0 FN=0" in validation
    assert "Rules TP=0 FP=0 FN=1" in test
    for report in (validation, test):
        assert "Grouped (checked-in) TP=1 FP=0 FN=0" in report
        assert "changed lemmas vs checked-in pairs=0" in report
    if reproduced:
        assert "Combined TP=1 FP=0 FN=0" in test
        assert "Combined (checked-in)" not in output
    else:
        assert "Combined TP=0 FP=0 FN=1" in test
        assert "Combined (checked-in) TP=1 FP=0 FN=0" in test
