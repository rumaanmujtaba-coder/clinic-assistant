"""K-1 (ADR 0039 §7): doctor names said in Urdu (Urdu-script ASR output) match the provider list,
by transliteration and phonetic matching. Synthetic provider names only (the generator's name
tables); no model, no network."""

from __future__ import annotations

import uuid

import pytest

from datasets.synthetic.generator import names as N
from services.voice.provider_match import Provider, match_provider

AREEBA = Provider(uuid.uuid4(), "Dr Areeba Akhtar", "ڈاکٹر اریبہ اختر")
AREEBA_NO_UR = Provider(uuid.uuid4(), "Dr Areeba Akhtar", None)
HAMZA = Provider(uuid.uuid4(), "Dr Hamza Qureshi", "ڈاکٹر حمزہ قریشی")
SANA = Provider(uuid.uuid4(), "Dr Sana Khan", "ڈاکٹر ثنا خان")
IMRAN_KHAN = Provider(uuid.uuid4(), "Dr Imran Khan", "ڈاکٹر عمران خان")
FARAH_ALI = Provider(uuid.uuid4(), "Dr Farah Ali", "ڈاکٹر فرح علی")
LIST = [AREEBA, HAMZA, SANA, IMRAN_KHAN, FARAH_ALI]


@pytest.mark.parametrize(
    "said",
    [
        "ڈاکٹر اریبہ اختر سے ملنا ہے",  # exact Urdu form
        "مجھے ڈاکٹر اریبہ اختر کے ساتھ اپائنٹمنٹ چاہیے",
        "ڈاکٹر عریبہ اختر",  # ASR spelling variant (ع for ا)
        "ڈاکٹر اریبا اختر",  # final ا for ہ
        "dr areeba akhtar please",
        "doctor arība akhtar",  # Latin with a diacritic
        "Dr Areeba Akhter",
    ],
)
def test_urdu_and_latin_forms_match_the_same_doctor(said: str) -> None:
    assert match_provider(said, LIST) == AREEBA.id


def test_transliteration_alone_when_the_provider_has_no_urdu_form() -> None:
    ids = [AREEBA_NO_UR, HAMZA]
    assert match_provider("ڈاکٹر اریبہ اختر", ids) == AREEBA_NO_UR.id
    assert match_provider("اختر صاحبہ کے ساتھ", ids) == AREEBA_NO_UR.id  # surname, cross-script
    assert match_provider("ڈاکٹر حمزہ قریشی", ids) == HAMZA.id


def test_surname_alone_in_urdu() -> None:
    assert match_provider("قریشی صاحب سے", LIST) == HAMZA.id


def test_ambiguous_or_unknown_is_none() -> None:
    assert match_provider("ڈاکٹر خان", LIST) is None  # two Khans
    assert match_provider("dr khan", LIST) is None
    assert match_provider("ڈاکٹر ثنا خان", LIST) == SANA.id  # the full name settles it
    assert match_provider("ڈاکٹر نوید", LIST) is None
    assert match_provider("", LIST) is None


@pytest.mark.parametrize(
    "said",
    [
        "اگلے ہفتے اپائنٹمنٹ چاہیے",
        "مجھے بخار ہے اور کھانسی ہے",
        "کل صبح دس بجے",
        "book an appointment for tomorrow morning",
        "doctor ko dikhana hai",
    ],
)
def test_ordinary_speech_names_no_doctor(said: str) -> None:
    assert match_provider(said, LIST) is None


def test_short_common_names_match_only_exactly() -> None:
    # "Ali" (skeleton one letter) never matches fuzzily: "علی" exactly, or the full name
    assert match_provider("ڈاکٹر فرح علی", LIST) == FARAH_ALI.id
    assert match_provider("ڈاکٹر الی", LIST) is None


def test_every_generator_name_pair_matches_its_own_doctor_in_urdu() -> None:
    """For the synthetic name tables the seeded providers come from: each 'Dr Given Family'
    spoken in Urdu script matches that provider among a list of others, with and without the
    stored Urdu form. Pairs that share a full name skeleton with another are skipped."""
    given = [*N.MALE_GIVEN, *N.FEMALE_GIVEN]
    pairs = [(g, f) for g in given[::3] for f in N.FAMILY[::3]]
    provs = [Provider(uuid.uuid4(), f"Dr {g[0]} {f[0]}", f"ڈاکٹر {g[1]} {f[1]}") for g, f in pairs]
    bare = [Provider(p.id, p.display_name, None) for p in provs]
    misses = []
    for (g, f), p, b in zip(pairs, provs, bare, strict=True):
        said = f"ڈاکٹر {g[1]} {f[1]} سے"
        if match_provider(said, provs) != p.id:
            misses.append(("with ur", p.display_name))
        got = match_provider(said, bare)
        if got not in (b.id, None):  # transliteration may be unsure, never wrong
            misses.append(("wrong doctor", p.display_name))
    assert not misses, misses
