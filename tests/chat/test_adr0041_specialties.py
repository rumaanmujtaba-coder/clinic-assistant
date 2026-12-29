"""ADR 0041 §1: everyday words for kinds of doctor, and the dev seed of synthetic doctors."""

from __future__ import annotations

import datetime as dt

import pytest

from scripts.db import seed_specialties
from services.chat import nlu
from services.chat.specialty_words import CODES, specialty_in
from services.voice.provider_match import Provider, best_provider

DAY = dt.date(2026, 12, 29)


@pytest.mark.parametrize(("text", "want"), [
    ("I need a skin doctor", "dermatology"), ("jild ka doctor chahiye", "dermatology"),
    ("مجھے جلد کے ڈاکٹر سے ملنا ہے", "dermatology"), ("جلد", "dermatology"),
    ("a women's doctor please", "gynaecology"), ("lady doctor", "gynaecology"),
    ("khawateen ki doctor", "gynaecology"), ("زنانہ ڈاکٹر", "gynaecology"),
    ("a children's doctor", "paediatrics"), ("bachon ka doctor", "paediatrics"),
    ("بچوں کے ڈاکٹر", "paediatrics"), ("heart specialist", "cardiology"),
    ("dil ka doctor", "cardiology"), ("دل کے ڈاکٹر", "cardiology"),
    ("ear nose and throat", "ent"), ("kaan naak gala", "ent"), ("کان، ناک اور گلے کا ڈاکٹر", "ent"),
    ("E.N.T. doctor", "ent"), ("eye doctor", "ophthalmology"), ("aankh ka doctor", "ophthalmology"),
    ("آنکھوں کے ڈاکٹر", "ophthalmology"), ("haddi ka doctor", "orthopaedics"),
    # "soon", not "skin"; two kinds; none; a word inside another word
    ("جلد از جلد وقت دیں", None), ("مجھے جلد اپائنٹمنٹ چاہیے", None), ("jaldi appointment", None),
    ("skin or heart doctor", None), ("an appointment on Friday", None),
    ("I want it this year", None), ("different time", None),
])  # fmt: skip
def test_everyday_words(text, want) -> None:  # noqa: ANN001
    assert specialty_in(text) == want


def test_every_code_is_known_everywhere() -> None:
    from services.chat.understanding import SPEC_LABEL
    from services.voice.brain import SPEC_MENU_PAGES

    assert set(CODES) == set(nlu.SPECIALTY_CODES) == set(SPEC_LABEL)
    assert set(CODES) == set(seed_specialties.DOCTORS)
    assert {s for _, specs in SPEC_MENU_PAGES for s in specs} <= set(CODES)


def test_the_callers_own_word_beats_the_model() -> None:
    p = {"intent": "book_appointment", "confidence": "high", "specialty": "general_practice"}
    assert nlu.outcome_from(p, "aankh ka doctor", DAY).slots["specialty"] == "ophthalmology"
    assert nlu.outcome_from(p, "a doctor", DAY).slots["specialty"] == "general_practice"


def test_seed_gives_two_doctors_with_times_and_is_rerunnable(su) -> None:  # noqa: ANN001
    now = dt.datetime.now(dt.UTC)
    with su.transaction(force_rollback=True):
        first = seed_specialties.seed(su, 14, now)
        assert all(v["doctors"] == 2 for v in first.values())
        for spec in seed_specialties.DOCTORS:
            n = su.execute(
                "SELECT count(DISTINCT p.id) FROM clinic.providers p JOIN clinic.slots s "
                "ON s.provider_id = p.id WHERE p.specialty = %s AND s.status = 'open' "
                "AND s.starts_at BETWEEN now() AND now() + interval '14 days'", (spec,),
            ).fetchone()[0]  # fmt: skip
            assert n >= 2, spec
        again = seed_specialties.seed(su, 14, now)
        assert all(v["doctors_added"] == v["times_added"] == 0 for v in again.values())
        n = su.execute("SELECT count(*) FROM clinic.audit_log WHERE action = "
                       "'dev.specialties_seeded'").fetchone()[0]  # fmt: skip
        assert n >= 2


def test_seed_is_refused_in_production(monkeypatch) -> None:  # noqa: ANN001
    from services.api import settings as st

    class Prod:
        clinic_deploy_profile = "production"

    monkeypatch.setattr(st, "get_settings", lambda: Prod())
    with pytest.raises(SystemExit, match="dev/test only"):
        seed_specialties.main([])


def test_synthetic_doctors_can_be_told_apart_by_name() -> None:
    import uuid

    docs = {uuid.uuid4(): d for two in seed_specialties.DOCTORS.values() for d in two}
    listed = [Provider(i, en, ur) for i, (en, ur) in docs.items()]
    for i, (en, ur) in docs.items():
        for said in (f"book with {en}", f"doctor {en.split()[-1]}", ur):
            assert best_provider(said, listed)[0] == i, said
