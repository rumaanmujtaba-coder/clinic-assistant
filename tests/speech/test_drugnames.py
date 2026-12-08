"""Drug-name correction: behaviour on typical ASR outputs (Phase 14, DEV examples)."""

from __future__ import annotations

import pytest

from services.speech.drugnames import DrugNameCorrector, correct
from services.speech.drugnames.phonetic import similarity, skeleton


@pytest.fixture(scope="module")
def c() -> DrugNameCorrector:
    return DrugNameCorrector()


@pytest.mark.parametrize(
    ("word", "expected"),
    [("Ciproxin", "sprksn"), ("Cyproxin", "sprksn"), ("سپروکسن", "sprksn"),
     ("सिप्रोक्सिन", "sprksn"), ("آگمنٹین", "gmntn"), ("Augmentin", "gmntn"),
     ("Glucophage", "glkfg")],
)  # fmt: skip
def test_skeleton_is_script_insensitive(word: str, expected: str) -> None:
    assert skeleton(word) == expected


def test_similarity_sound_classes() -> None:
    assert similarity("brfn", "brfn") == 1.0
    assert similarity("brfn", "prfn") == 1 - 0.5 / 4  # p/b same class
    assert similarity("brfn", "krfn") == 1 - 1 / 4


def test_exact_latin_name_is_matched_and_text_unchanged(c: DrugNameCorrector) -> None:
    r = c.correct("Panadol le raha hoon, do tablet")
    (m,) = r.mentions
    assert (m.action, m.name, m.method, m.formulary_ids) == (
        "matched",
        "Panadol",
        "exact_latin",
        ("F001",),
    )
    assert r.marked_text == r.original_text


def test_urdu_script_formulary_spelling_is_corrected_and_marked(c: DrugNameCorrector) -> None:
    r = c.correct("مجھے پیناڈول چاہیے")
    (m,) = r.mentions
    assert (m.action, m.name, m.method) == ("corrected", "Panadol", "exact_urdu")
    assert 'heard "پیناڈول"' in r.marked_text


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("I need to reschedule and also ask about Cyproxin.", "Ciproxin"),  # spike clip03
        ("آگمنٹین کی ڈوز کے بارے میں پوچھنا تھا", "Augmentin"),  # spike clip08
        ("ब्रुफ़ेन 400 mg दिन में दो बार", "Brufen"),  # Devanagari ASR output
        ("Bruphen ki goli", "Brufen"),
        ("لیسکس 40 ملی گرام", "Lasix"),
    ],
)
def test_confident_corrections(c: DrugNameCorrector, text: str, name: str) -> None:
    r = c.correct(text)
    assert [m.name for m in r.corrections] == [name], r.to_audit()


def test_flag_lists_formulary_suggestions(c: DrugNameCorrector) -> None:
    r = c.correct("haan sirf bruphen")  # 4-letter name, no cue nearby: flagged, not replaced
    (flag,) = r.mentions
    assert flag.action == "flagged" and flag.name == "Brufen"
    assert "possible drug name: Brufen?" in r.marked_text


def test_audit_payload(c: DrugNameCorrector) -> None:
    a = c.correct("Cyproxin 500 mg").to_audit()
    assert a["algorithm_version"] == "drugnames-v1"
    assert len(a["lexicon_sha256"]) == 64
    assert a["mentions"][0]["original"] == "Cyproxin"
    assert a["mentions"][0]["formulary_ids"] == ["F019"]


def test_module_level_correct_and_no_mentions() -> None:
    r = correct("Hi, I'd like to book an appointment with Dr. Ahmed for next Tuesday morning.")
    assert r.mentions == () and r.marked_text == r.original_text
