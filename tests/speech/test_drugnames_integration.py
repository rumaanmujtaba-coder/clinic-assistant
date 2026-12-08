"""Drug-name correction wired into the patient transcript (ADR 0029 §6; H08-C5, rule 1).

- every patient line (chat and voice) is stored with its correction; the PATIENT never sees it,
  the front desk does (marked text, corrections, flags);
- the red-flag rules / intent keep the original text;
- patient medication list first ONLY after verification; an exact formulary name always wins;
- a corrector fault never blocks the turn (stored as "drug-name check unavailable");
- the audit entry has versions, sources and formulary ids, never the transcript text.
No model is called (fake models)."""

from __future__ import annotations

import uuid

import pytest

from services.speech.drugnames import transcript as tr
from services.speech.drugnames.corrector import CorrectionResult, DrugMention
from tests.chat.fixtures import FakeIntent, fake_models
from tests.chat.test_chat_api import _say, _start


def _m(start, end, action, name, method, fid="F011"):  # noqa: ANN001, ANN202
    return DrugMention(start, end, "x", action, name, (fid,), "brand", 0.9, method)


def test_merge_exact_formulary_name_beats_a_patient_list_correction() -> None:
    text = "Brufen please"
    patient = CorrectionResult(text, (_m(0, 6, "corrected", "Augmentin", "fuzzy"),))
    full = CorrectionResult(text, (_m(0, 6, "matched", "Brufen", "exact_latin", "F002"),))
    merged = tr.merge(text, patient, full)
    assert [(m.name, src) for m, src in merged] == [("Brufen", tr.FORMULARY)]


def test_merge_patient_list_wins_over_a_formulary_flag() -> None:
    text = "agmentin please"
    patient = CorrectionResult(text, (_m(0, 8, "corrected", "Augmentin", "fuzzy"),))
    full = CorrectionResult(text, (_m(0, 8, "flagged", "Augmentin", "fuzzy"),))
    merged = tr.merge(text, patient, full)
    assert [(m.action, src) for m, src in merged] == [("corrected", tr.PATIENT_LIST)]


def test_unverified_uses_the_formulary_only() -> None:
    class NoDB:
        def execute(self, *_a):  # noqa: ANN002, ANN202
            raise AssertionError("no patient data may be read for an unverified caller")

    dn = tr.annotate("I need Augmentin", conn=NoDB(), verified_patient_id=None)
    assert dn["patient_list_used"] is False
    assert [m["source"] for m in dn["mentions"]] == [tr.FORMULARY]


def test_patient_list_first_after_verification(population_db_conn) -> None:
    row = population_db_conn.execute(
        "SELECT m.patient_id, f.brand_names FROM clinic.medications m "
        "JOIN clinic.formulary f ON f.id = m.formulary_id "
        "WHERE m.status = 'active' AND cardinality(f.brand_names) > 0 LIMIT 1"
    ).fetchone()
    pid, brands = row
    brand = brands[0]
    dn = tr.annotate(f"I need more {brand}", conn=population_db_conn, verified_patient_id=pid)
    assert dn["patient_list_used"] is True
    assert any(m["name"] == brand for m in dn["mentions"])


def test_corrector_fault_never_raises(monkeypatch) -> None:
    def boom():  # noqa: ANN202
        raise FileNotFoundError("formulary missing")

    monkeypatch.setattr(tr, "_full", boom)
    assert tr.annotate("Augmentin") == tr.UNAVAILABLE


@pytest.fixture
def chat(api, chat_templates):  # noqa: ANN001, ANN201
    models = fake_models(intent=FakeIntent("faq_fees"))
    body, h = _start(api, models)
    return body, h


def test_line_stored_with_correction_staff_see_it_patient_does_not(chat, api, factory, su) -> None:
    body, h = chat
    out = _say(api, h, "Augmentin ki fees kya hai")
    # the patient's own view: their words verbatim, no correction fields
    mine = api.get("/chat/conversations/current", headers=h).json()["messages"]
    assert all("drug_names" not in m for m in mine)
    assert all("drug_names" not in m for m in out["new_messages"])
    # the front desk: marked text + flags/corrections
    fd = factory.user("front_desk")
    view = api.get(
        f"/frontdesk/conversations/{body['id']}", headers={"Authorization": f"Bearer {fd.token}"}
    ).json()
    lines = [m for m in view["messages"] if m["role"] == "patient"]
    assert lines and lines[-1]["text"] == "Augmentin ki fees kya hai"  # original kept
    assert "marked_text" in lines[-1]["drug_names"]
    # stored + audited without text
    dn = su.execute(
        "SELECT drug_names FROM clinic.chat_messages WHERE conversation_id = %s "
        "AND role = 'patient' ORDER BY id DESC LIMIT 1",
        (uuid.UUID(body["id"]),),
    ).fetchone()[0]
    assert dn["mentions"][0]["name"] == "Augmentin" and dn["mentions"][0]["source"] == "formulary"
    det = su.execute(
        "SELECT details FROM audit_log WHERE action = 'transcript.drug_names' "
        "ORDER BY seq DESC LIMIT 1"
    ).fetchone()[0]
    assert det["mentions"][0]["formulary_ids"] == ["F011"]
    assert "Augmentin ki fees" not in str(det) and "marked_text" not in det
