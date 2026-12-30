from pathlib import Path
from zipfile import ZipFile

import pytest

from src.importer.parsers.grammardb import iter_paradigms
from src.modules.dictionaries.dto import Form, Paradigm
from src.modules.dictionaries.grammar import grammar_features
from src.modules.dictionaries.normalization import accented_key, lookup_key


def _archive(tmp_path: Path, *wordlists: str) -> Path:
    path = tmp_path / "grammardb.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("ocr/slovy.txt", "not XML")
        for index, xml in enumerate(wordlists):
            archive.writestr(f"{index}.xml", f"<Wordlist>{xml}</Wordlist>")
    return path


def test_readings_keep_stress_and_source_order(tmp_path: Path) -> None:
    path = _archive(
        tmp_path,
        """
        <Paradigm pdgId="1022579" lemma="саба+ка" tag="NCAINM2">
            <Variant id="a" lemma="саба+ка"><Form tag="IP">саба+камі</Form></Variant>
        </Paradigm>
        <Paradigm pdgId="1019930" lemma="ма+ра" tag="NCIINF2">
            <Variant id="a" lemma="ма+ра">
                <Form tag="GS">ма+ры</Form><Form tag="NP">ма+ры</Form>
            </Variant>
        </Paradigm>
        <Paradigm pdgId="1200800" lemma="мара+" tag="NCAINF2">
            <Variant id="a" lemma="мара+"><Form tag="DS">мары+</Form></Variant>
        </Paradigm>
        """,
        """
        <Paradigm pdgId="1159723" lemma="мары+ць" tag="VTMN2">
            <Variant id="a" lemma="мары+ць"><Form tag="I2S">мары+</Form></Variant>
        </Paradigm>
        """,
    )
    facts = list(iter_paradigms(path))
    assert list(iter_paradigms(path)) == facts
    assert [p.locator for p in facts] == ["1022579", "1019930", "1200800", "1159723"]
    dog = facts[0]
    assert dog.lemma == "саба́ка"
    assert lookup_key(dog.forms[0].spelling) == "сабакамі"
    readings = [
        (p.lemma, p.part_of_speech, f.tag, accented_key(f.spelling))
        for p in facts
        for f in p.forms
        if lookup_key(f.spelling) == "мары"
    ]
    assert readings == [
        ("ма́ра", "NOUN", "GS", "ма́ры"),
        ("ма́ра", "NOUN", "NP", "ма́ры"),
        ("мара́", "NOUN", "DS", "мары́"),
        ("мары́ць", "VERB", "I2S", "мары́"),
    ]


def test_variant_suffixes_are_part_of_each_reading(tmp_path: Path) -> None:
    path = _archive(
        tmp_path,
        """
        <Paradigm pdgId="1042547" lemma="ра+нча" tag="N">
            <Variant id="a" lemma="ра+нча" tag="CIINN0">
                <Form tag="GS">ра+нча</Form>
            </Variant>
            <Variant id="b" lemma="ра+нча" tag="CIINN1">
                <Form tag="GS">ра+нча</Form>
            </Variant>
        </Paradigm>
        <Paradigm pdgId="2" lemma="да+ць">
            <Variant id="b" lemma="да+ць" tag="VTPN3"><Form tag="0">да+ць</Form></Variant>
        </Paradigm>
        """,
    )
    noun, verb = iter_paradigms(path)
    assert noun.spellings == ()
    assert noun.forms == (
        Form(spelling="ра́нча", variant="a", tag="CIINN0GS"),
        Form(spelling="ра́нча", variant="b", tag="CIINN1GS"),
    )
    assert [grammar_features(noun.tag, f.tag)["declension"] for f in noun.forms] == [
        "indeclinable",
        "first",
    ]
    assert verb.part_of_speech == "VERB"
    assert verb.tag == ""
    assert grammar_features(verb.tag, verb.forms[0].tag) == grammar_features("VTPN3", "0")


def test_empty_slots_are_distinct_from_empty_tags(tmp_path: Path) -> None:
    path = _archive(
        tmp_path,
        """
        <Paradigm pdgId="1" lemma="У" tag="I">
            <Variant id="a" lemma="У">
                <Form tag="" /><Form tag=""> </Form><Form tag="">У</Form>
            </Variant>
            <Variant id="b" lemma="Ў" type="nonstandard"><Form tag="">Ў</Form></Variant>
        </Paradigm>
        <Paradigm pdgId="2" lemma="Ма+й" tag="NPIINM1">
            <Variant id="a" lemma="Ма+й"><Form tag="GS"/></Variant>
        </Paradigm>
        """,
    )
    preposition, empty = iter_paradigms(path)
    assert preposition == Paradigm(
        locator="1",
        lemma="У",
        part_of_speech="ADP",
        tag="I",
        spellings=("Ў",),
        forms=(
            Form(spelling="У", tag="", variant="a"),
            Form(spelling="Ў", tag="", variant="b", kind="nonstandard"),
        ),
    )
    assert empty.lemma == "Ма́й"
    assert empty.forms == ()


@pytest.mark.parametrize(
    ("tag", "part"),
    [
        ("AQP", "ADJ"),
        ("PPPP", "VERB"),
        ("SNP2", "PRON"),
        ("MAOS", "NUM"),
        ("RA", "ADV"),
        ("CSX", "SCONJ"),
        ("Y", "INTJ"),
        ("E", "PART"),
        ("W", "ADV"),
        ("Z", "X"),
    ],
)
def test_part_of_speech_comes_from_the_tag(tmp_path: Path, tag: str, part: str) -> None:
    xml = f'<Paradigm pdgId="1" lemma="тэст" tag="{tag}"/>'
    (record,) = iter_paradigms(_archive(tmp_path, xml))
    assert record.part_of_speech == part


def test_duplicate_id_fails_only_when_reached_across_members(tmp_path: Path) -> None:
    xml = '<Paradigm pdgId="1" lemma="і+" tag="CKX"/>'
    records = iter_paradigms(_archive(tmp_path, xml, xml))
    assert next(records).part_of_speech == "CCONJ"
    with pytest.raises(ValueError, match="Duplicate GrammarDB pdgId 1"):
        next(records)


@pytest.mark.parametrize(
    ("xml", "error"),
    [
        ("", "No GrammarDB paradigms"),
        ('<Paradigm lemma="а" tag="Y"/>', "pdgId"),
        ('<Paradigm pdgId="1" tag="Y"/>', "lemma"),
        ('<Paradigm pdgId="1" lemma="а" tag="?"/>', "part of speech"),
    ],
)
def test_invalid_source_is_not_an_empty_import(tmp_path: Path, xml: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        list(iter_paradigms(_archive(tmp_path, xml)))


def test_nominal_features_depend_on_pos_and_tag_position() -> None:
    assert grammar_features("NCAINM2", "IP") == {
        "noun_type": "common",
        "animacy": "animate",
        "personal": "no",
        "abbreviation": "none",
        "gender": "masculine",
        "declension": "second",
        "case": "instrumental",
        "number": "plural",
    }
    assert grammar_features("NPIINS5", "GSF")["gender"] == "feminine"
    assert "gender" not in grammar_features("NCIINP7", "NP")
    assert grammar_features("NCIINU5")["number"] == "plural"
    assert grammar_features("NCIINU5", "NP")["plural_only"] == "yes"
    assert "plural_only" not in grammar_features("NCIINS5", "NP")
    assert grammar_features("AQS", "GSF") == {
        "adjective_type": "qualitative",
        "degree": "superlative",
        "case": "genitive",
        "number": "singular",
        "gender": "feminine",
    }
    assert grammar_features("SNP3", "FDS")["case"] == "dative"
    assert grammar_features("MAOS", "FDS")["gender"] == "feminine"
    assert grammar_features("RA", "C") == {"derived_from": "adjective", "degree": "comparative"}


def test_verbs_participles_and_converbs() -> None:
    assert grammar_features("VTMN2", "I2S") == {
        "transitivity": "transitive",
        "aspect": "imperfective",
        "reflexive": "no",
        "conjugation": "second",
        "mood": "imperative",
        "person": "second",
        "number": "singular",
    }
    assert grammar_features("VIMR1", "RG")["verb_form"] == "converb"
    assert grammar_features("VTPN1", "0")["verb_form"] == "infinitive"
    assert grammar_features("VIPN", "2F3P")["tense"] == "future"
    assert grammar_features("VIMN1", "R3S")["person"] == "third"
    assert grammar_features("VTPN1", "PSF")["gender"] == "feminine"
    assert "person" not in grammar_features("VTPN1", "PP")
    assert grammar_features("PPPP", "HSF") == {
        "verb_form": "participle",
        "voice": "passive",
        "aspect": "perfective",
        "tense": "past",
        "number": "singular",
        "gender": "feminine",
    }
