import json
from pathlib import Path

import pytest

from src.importer.parsers.articles import iter_articles
from src.modules.dictionaries.dto import Article, Example, Synonym


def _read(tmp_path: Path, source: str, html: str, labels: str = "") -> list[Article]:
    path = tmp_path / f"{source}.html"
    path.write_text(html, encoding="utf-8")
    abbreviations = None
    if labels:
        abbreviations = tmp_path / "abbr.txt"
        abbreviations.write_text(labels, encoding="utf-8")
    return list(iter_articles(source, path, abbreviations))


def test_tsbm_separates_homonyms_variants_and_submeanings(tmp_path: Path) -> None:
    first, second = _read(
        tmp_path,
        "tsbm",
        """
        <style>v-abbr { color: darkgreen; }</style>
        <p class="ms-0"><strong class="hw" id="a">а</strong>
        <strong><span style="color: darkblue"><sup>1</sup></span></strong>,
        <span style="color: brown"><v-abbr>нескл.</v-abbr>, <v-abbr>н.</v-abbr></span></p>
        <p class="ms-2"><v-abbr>Разм.</v-abbr></p>
        <p class="ms-2"><strong>1.</strong>&nbsp;Літара. <v-ex>Вялікае А.</v-ex>
        <strong><span style="color: crimson"><v-abbr>//</v-abbr></span></strong>
        <v-abbr>перан.</v-abbr> Гук.
        <v-ex>Доўгае а. □ Хто сказаў а, той павінен сказаць і бэ.</v-ex>
        <i><span style="color: midnightblue"><v-abbr>Прыказка</v-abbr></span></i>
        <i><span style="color: midnightblue">.</span></i></p>
        <p class="ms-2">•••</p>
        <p class="ms-2"><strong><v-ex>Ад а да я</v-ex></strong> — усё.</p>
        <p class="ms-4">[З лац.]</p>
        <p class="ms-0"><strong class="hw">а</strong><sup>2</sup>, <v-abbr>злучн.</v-abbr></p>
        <p class="ms-2">Злучае сказы.</p>
        """,
        '#NAME "Abbrev"\nразм.\n\tразмоўнае слова\nперан.\n\tпераноснае\n',
    )
    assert (first.locator, second.locator) == ("a", "a#2")
    assert (first.homonym, second.homonym) == ("1", "2")
    assert first.lemma == second.lemma == "а"
    assert first.part_of_speech == "NOUN"
    assert first.grammar == "нескл., н."
    assert first.labels == ("нескл.", "н.", "Разм. (размоўнае слова)")
    main, shade = first.definitions
    assert main.number == shade.number == "1"
    assert main.text == "Літара."
    assert main.examples == (Example(text="Вялікае А."),)
    assert shade.text == "перан. Гук."
    assert shade.labels == ("перан. (пераноснае)",)
    assert shade.examples == (
        Example(text="Доўгае а."),
        Example(text="Хто сказаў а, той павінен сказаць і бэ.", citation="Прыказка."),
    )
    assert shade.notes == ("[З лац.]",)
    assert first.phrases == ("Ад а да я — усё.",)
    assert second.definitions[0].text == "Злучае сказы."


def test_tsbm_writes_stress_and_references_without_losing_display_text(tmp_path: Path) -> None:
    (article,) = _read(
        tmp_path,
        "tsbm",
        """
        <p class="ms-0"><strong class="hw" id="akidac">акі<span class="accent">да́</span>ць</strong>,
        ‑аю, ‑аеш, ‑ае і <strong class="hw">акі́дваць</strong>, ‑аю, ‑аеш, ‑ае.</p>
        <p class="ms-2"><strong>1.</strong> <v-abbr>Незак.</v-abbr> да акінуць.
        // гл. акідка <sup>2</sup> (у 1 знач.).</p>
        <p class="ms-2"><strong>2.</strong> Тое, што і «абвесці».</p>
        """,
    )
    assert article.lemma == "акіда́ць"
    assert article.part_of_speech == "VERB"
    assert article.spellings == ("акі́дваць",)
    first, second, third = article.definitions
    assert first.reference == "акінуць"
    assert second.reference == "акідка"
    assert second.reference_number == "2"
    assert second.text.endswith("² (у 1 знач.).")
    assert third.reference == "абвесці"
    assert third.number == "2"


def test_tsblm_keeps_examples_phrases_and_related_forms_on_their_owners(tmp_path: Path) -> None:
    main, following = _read(
        tmp_path,
        "tsblm2022",
        """
        <p><strong class="hw">сло́ва</strong>¹, -а, <i><v-abbr>н.</v-abbr></i></p>
        <p class="ms-2"><strong>1.</strong> Моўная адзінка.</p>
        <p class="ms-4"><v-ex><i>Сказаць с.</i></v-ex></p>
        <p>|| <i><v-abbr>прым.</v-abbr></i> <strong class="hw-alt">сло́ўны</strong>, -ая, -ае.</p>
        <p class="ms-4"><v-ex><i>Слоўны выраз.</i></v-ex></p>
        <p class="ms-2"><strong>2.</strong> <i><v-abbr>перан.</v-abbr></i>
        <strong class="hw">сло́вы</strong>. Абяцанне.</p>
        <p><v-abbr>◊</v-abbr></p>
        <p class="ms-2"><strong class="phr">З чужых слоў</strong> —
        з таго, што сказана кім<v-abbr>-н.</v-abbr>
        <p class="ms-4"><v-ex><i>Я ведаю з чужых слоў.</i></v-ex></p>
        <hr/>
        <p><strong class="hw">сло́ўны</strong> <i><v-abbr>гл.</v-abbr></i> слова¹.</p>
        <hr/>
        """,
        "перан.\n\tпераноснае\n",
    )
    assert main.spellings == ()
    first, second = main.definitions
    assert first.examples == (Example(text="Сказаць с."),)
    assert second.text == "перан. сло́вы. Абяцанне."
    assert second.labels == ("перан. (пераноснае)",)
    assert main.related == ("прым. сло́ўны, -ая, -ае. Слоўны выраз.",)
    assert main.phrases == ("З чужых слоў — з таго, што сказана кім-н. Я ведаю з чужых слоў.",)
    assert following.definitions[0].reference == "слова"
    assert following.definitions[0].reference_number == "1"


def test_tsblm_corrected_header_variants_inline_definitions_and_locators(tmp_path: Path) -> None:
    corrected, linked, inline, duplicate = _read(
        tmp_path,
        "tsblm2022",
        """
        <p><del><strong class="hw">гразе-каме́нны</strong></del>
        <ins><strong class="hw">гразекаме́нны</strong></ins>, -ая, -ае (<v-abbr>спец.</v-abbr>).</p>
        <p class="ms-2">З <del>гразі</del> <ins>бруду</ins> і камення.</p><hr/>
        <p><strong class="hw">вугля...</strong>¹ (гл. <strong class="hw">вугле...</strong>²).</p>
        <hr/>
        <p><strong class="hw">квашані́на</strong>, -ы, <v-abbr>ж.</v-abbr>
        (<v-abbr>разм.</v-abbr>) Халадзец, студзень.</p><hr/>
        <p><strong class="hw">квашані́на</strong> і <strong class="hw">сту́дзень</strong>,
        <v-abbr>ж.</v-abbr></p><p>Страва.</p>
        """,
    )
    assert corrected.lemma == "гразекаме́нны"
    assert corrected.part_of_speech == "ADJ"
    assert corrected.definitions[0].text == "З бруду і камення."
    assert linked.spellings == ()
    assert linked.homonym == "1"
    assert linked.definitions[0].reference == "вугле..."
    assert linked.definitions[0].reference_number == "2"
    assert inline.grammar == "-ы, ж. (разм.)"
    assert inline.definitions[0].text == "Халадзец, студзень."
    assert duplicate.lemma == inline.lemma
    assert duplicate.locator != inline.locator
    assert duplicate.spellings == ("сту́дзень",)


def test_klyshka_preserves_context_register_and_numbered_stress(tmp_path: Path) -> None:
    numbered, labelled, phrases = _read(
        tmp_path,
        "klyshka",
        """
        <strong class="hw" id="галіна">галіна</strong>,
        <br><b>1.</b> гал<u>і</u>на / <i>звычайна сухая</i>: сук; лапа (<i>перан.</i>)
        <br><b>2.</b> галін<u>а</u>; участак, ніва (<i>перан.</i>)<hr/>
        <strong class="hw">абдымкі</strong> (<i>мн.</i>); абоймы (<i>мн., разм.</i>)<hr/>
        <strong class="hw">плакаць</strong>, рыдаць; усхліпваць, (<i>разм.</i>) □ ліць слёзы
        """,
    )
    assert numbered.lemma == "галіна"
    dry, figurative, area = numbered.synonyms
    assert dry == (Synonym(spelling="галі́на"), Synonym(spelling="сук", label="звычайна сухая"))
    assert figurative[1] == Synonym(spelling="лапа", label="звычайна сухая, перан.")
    assert [s.spelling for s in area] == ["галіна́", "участак", "ніва"]
    assert labelled.synonyms == (
        (Synonym(spelling="абдымкі", label="мн."), Synonym(spelling="абоймы", label="мн., разм.")),
    )
    assert all(group[0].spelling == "плакаць" for group in phrases.synonyms)
    assert phrases.synonyms[1][1] == Synonym(spelling="усхліпваць", label="разм.")
    assert phrases.synonyms[2][1].spelling == "ліць слёзы"


@pytest.mark.parametrize(
    ("source", "html"),
    [
        ("unknown", ""),
        ("tsbm", "<style>p{}</style>"),
        ("tsbm", "<p>Orphan definition</p>"),
        ("tsblm2022", '<p><strong class="hw">а</strong></p>'),
        ("tsblm2022", "<script>unexpected()</script>"),
        ("klyshka", '<strong class="hw">адзін</strong>'),
        ("klyshka", '<strong class="hw">а</strong>, б<hr/>broken'),
    ],
)
def test_invalid_input_cannot_silently_drop_records(tmp_path: Path, source: str, html: str) -> None:
    with pytest.raises(ValueError, match="source|articles|block"):
        _read(tmp_path, source, html)


def test_tsblm_adjacent_cross_references_without_separator(tmp_path: Path) -> None:
    articles = _read(
        tmp_path,
        "tsblm2022",
        """
        <p><strong class="hw">дабе́льваць</strong> <i><v-abbr>гл.</v-abbr></i> дабяліць.</p>
        <p><strong class="hw">дабіра́цца</strong> <i><v-abbr>гл.</v-abbr></i> дабрацца.</p>
        """,
    )
    assert [(a.lemma, a.definitions[0].reference) for a in articles] == [
        ("дабе́льваць", "дабяліць"),
        ("дабіра́цца", "дабрацца"),
    ]


def test_klyshka_phrase_resets_the_previous_usage_context(tmp_path: Path) -> None:
    (article,) = _read(
        tmp_path,
        "klyshka",
        '<strong class="hw">араць</strong>, узорваць / <i>увосень пад яравыя</i>: зябліць'
        " □ гнаць баразну",
    )
    common, autumn, phrase = article.synonyms
    assert common[1].spelling == "узорваць"
    assert autumn[1] == Synonym(spelling="зябліць", label="увосень пад яравыя")
    assert phrase[1] == Synonym(spelling="гнаць баразну")


def test_numeral_in_inflection_note_does_not_override_gender(tmp_path: Path) -> None:
    (article,) = _read(
        tmp_path,
        "tsblm2022",
        """
        <p><strong class="hw">акно́</strong>, -а́, <v-abbr>мн.</v-abbr> во́кны і
        (з <v-abbr>ліч.</v-abbr> 2, 3, 4) акны́, ако́н, <v-abbr>н.</v-abbr></p>
        <p>Абмежаваны праём.</p>
        """,
    )
    assert article.part_of_speech == "NOUN"


def test_klyshka_context_directly_introducing_phrases_is_kept(tmp_path: Path) -> None:
    (article,) = _read(
        tmp_path,
        "klyshka",
        '<strong class="hw">разам</strong>, сумесна / <i>удваіх</i>: □ на пару, у пары',
    )
    assert article.synonyms[1][1:] == (
        Synonym(spelling="на пару", label="удваіх"),
        Synonym(spelling="у пары", label="удваіх"),
    )


def test_previous_verbum_examples_retain_meaning_offline(tmp_path: Path) -> None:
    """Highlight wrappers are inserted by Verbum and absent from the local editions."""

    def parse_fixture(name: str) -> Article:
        fixture = Path(__file__).parent / "fixtures" / "verbum" / f"{name}.json"
        data = json.loads(fixture.read_text(encoding="utf-8"))
        path = tmp_path / f"{name}.html"
        content = data["Content"].replace("<highlight>", "").replace("</highlight>", "")
        path.write_text(content, encoding="utf-8")
        (entry,) = iter_articles(data["DictionaryID"], path)
        return entry

    adjective = parse_fixture("tsbm_punsovy")
    assert adjective.lemma == "пунсо́вы"
    assert adjective.definitions[0].examples[1].citation == "Савіцкі."
    castle = parse_fixture("tsbm_notes_phrases")
    assert castle.lemma == "за́мак"
    assert len(castle.definitions) == 3
    assert castle.definitions[0].examples[0].citation == "Карпаў."
    assert len(castle.phrases) == 1
    heavy = parse_fixture("tsblm_alternatives")
    assert heavy.spellings == ("цяжкі́",)
    assert len(heavy.phrases) == 4
    soon = parse_fixture("klyshka_synonyms")
    assert len(soon.synonyms) == 4
    assert soon.synonyms[0][1].spelling == "хутка"
