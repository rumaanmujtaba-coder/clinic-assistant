"""E-z / T-17 and T-15 (owner manual test 2026-12-23) through the chat API, fake models only.

- Intake starts whenever THIS message routes to nurse review or urgent, verified or not; never on
  an emergency latch, never while staff hold the chat, never twice in one conversation.
- The DRAFT triage proposal of an unverified chat has patient_id NULL and intake_ref = the
  conversation; the nurse console shows it unverified, then linked to the patient once the chat
  is verified (derived; the triage row is never edited).
- T-15: an urgent message from a patient who has not verified: "to book a same-day appointment,
  please verify your identity" + the same-day time; booking verifies first; after the booking
  the intake questions follow. Until that template is approved: the approved same-day offer.

Synthetic data only; no model is called."""

from __future__ import annotations

import datetime as dt
import itertools
import os

import pytest

import services.chat.engine as engine_mod
from services.safety.redflag.engine import Route
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _keys, _say, _start
from tests.frontdesk.fixtures import World
from tests.frontdesk.test_api import _verify

_N = itertools.count()


@pytest.fixture
def world(su, fd_templates) -> World:  # noqa: ANN001
    """Like the front-desk `world`, with names of its own: the shared fixture's "Syn PatientN"
    rows are counted by the patient-lookup name search (LIMIT 20) later in the session."""
    n = next(_N)
    tag = f"t17_{os.getpid()}_{n}"
    pid = su.execute(
        "INSERT INTO providers (display_name, specialty) VALUES ('Dr Test Provider', %s) "
        "RETURNING id",
        (tag,),
    ).fetchone()[0]
    base = dt.datetime.combine(
        dt.date.today() + dt.timedelta(days=3), dt.time(9, 0), dt.timezone(dt.timedelta(hours=5))
    )
    slots = [
        su.execute(
            "INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s) RETURNING id",
            (pid, base + dt.timedelta(minutes=20 * i), base + dt.timedelta(minutes=20 * i + 20)),
        ).fetchone()[0]
        for i in range(3)
    ]
    patients = []
    for i in range(3):
        mrn, dob = f"SYN-T17-{os.getpid()}-{n}-{i}", dt.date(1990 + i, 2 + i, 3 + i)
        phone = f"+9200{os.getpid() % 100000:05d}{(n + 50) % 100:02d}{i + 5}"  # not world's
        p = su.execute(
            "INSERT INTO patients (mrn, given_name, family_name, date_of_birth, phone) "
            "VALUES (%s, 'Synt', %s, %s, %s) RETURNING id",
            (mrn, f"Tseventeen{i}", dob, phone),
        ).fetchone()[0]
        patients.append((p, mrn, phone, dob))
    return World(pid, tag, slots, patients)


# The four language mixes of the owner's tests (English, Urdu script, Roman Urdu, mixed).
COUGH = [
    "No chest pain, no breathing problem, just a cough for 3 days",
    "سینے میں درد نہیں، سانس ٹھیک ہے، بس تین دن سے کھانسی ہے",
    "Seene mein dard nahi, bas 3 din se khansi hai",
    "Chest pain nahi hai, just khansi for 3 din",
]


def _ref(su, cid) -> str:  # noqa: ANN001
    return su.execute("SELECT ref FROM chat_conversations WHERE id = %s", (cid,)).fetchone()[0]


def _intake_rows(su, cid) -> list[tuple]:  # noqa: ANN001
    return su.execute(
        "SELECT question, answer_code, chat_message_id IS NOT NULL, triage_result_id "
        "FROM intake_answers WHERE conversation_id = %s ORDER BY id",
        (cid,),
    ).fetchall()


def _review(intent: str = "other", inbound: str = "safe"):  # noqa: ANN202
    return fake_models(
        classifier=FakeClassifier(Route.NURSE_REVIEW, "other_red_flag", symptoms=("cough",)),
        inbound=FakeInbound(inbound),
        intent=FakeIntent(intent),
    )


def _answer_all(api, h, models) -> dict:  # noqa: ANN001
    models.classifier.route = Route.ROUTINE
    _say(api, h, "4")  # onset: more than a week
    _say(api, h, "1")  # severity: mild
    return _say(api, h, "1")  # history: none


# -- E-z: intake on nurse review / urgent, verified or not ----------------------------------------
@pytest.mark.parametrize("text", COUGH)
def test_nurse_review_starts_intake_unverified_all_language_mixes(api, chat_templates, su, text):
    models = _review()
    body, h = _start(api, models)
    out = _say(api, h, text)
    assert out["action"] == "intake" and _keys(out)[-1] == "intake.onset"
    assert out["ui"] == {"kind": "options", "options": ["1", "2", "3", "4"]}
    assert out["verified"] is False
    rows = _intake_rows(su, body["id"])
    assert rows == [("complaint", None, True, None)]  # the complaint is this message
    if text != COUGH[0] and text != COUGH[3]:
        assert any("\u0600" <= ch <= "\u06ff" for ch in out["messages"][-1]["text"])  # UR form


def test_guard_flag_with_health_content_starts_intake_instead_of_the_refusal(
    api, chat_templates, su
) -> None:
    body, h = _start(api, _review(inbound="unsafe"))
    out = _say(api, h, COUGH[0])
    keys = _keys(out)
    assert keys[-1] == "intake.onset" and "safety.inbound_refusal" not in keys
    ref = _ref(su, body["id"])
    # nothing lowered: the nurse review rows are still there (classifier + guard B)
    rows = su.execute("SELECT severity FROM escalations WHERE conversation_ref = %s", (ref,))
    sev = {r[0] for r in rows.fetchall()}
    assert sev == {"review"}


def test_admin_request_first_then_the_deferred_intake(api, chat_templates, su, world) -> None:
    models = _review("book_appointment")
    models.intent.slots = {"specialty": world.specialty}
    body, h = _start(api, models)
    out = _say(api, h, "I need a check-up, I have had a mild cough")
    assert out["action"] == "book_appointment" and _keys(out)[-1] == "chat.slots_offered"
    assert [r[0] for r in _intake_rows(su, body["id"])] == ["complaint"]  # deferred, not asked
    models.classifier.route = Route.ROUTINE
    models.intent.intent = "other"
    out = _say(api, h, "ok thanks")
    assert out["action"] == "intake" and _keys(out)[-1] == "intake.onset"


def test_no_intake_on_an_emergency(api, chat_templates, su) -> None:
    models = fake_models(intent=FakeIntent("report_symptoms"))
    body, h = _start(api, models)
    out = _say(api, h, "I have crushing chest pain and I am sweating")
    assert out["action"] == "escalated" and "intake.onset" not in _keys(out)
    # after the emergency a nurse-review message gets the staff notice, never the intake
    models.classifier = FakeClassifier(Route.NURSE_REVIEW, "other_red_flag")
    out = _say(api, h, COUGH[0])
    assert "intake.onset" not in _keys(out)
    assert _intake_rows(su, body["id"]) == []


def test_no_intake_while_staff_hold_the_chat(api, chat_templates, su, factory) -> None:
    body, h = _start(api, _review())
    fd = factory.user("front_desk")
    r = api.post(f"/frontdesk/conversations/{body['id']}/takeover",
                 headers={"Authorization": f"Bearer {fd.token}"})  # fmt: skip
    assert r.status_code == 200, r.text
    out = _say(api, h, COUGH[0])
    assert out["action"] == "human" and "intake.onset" not in _keys(out)
    assert _intake_rows(su, body["id"]) == []


def test_never_a_second_automatic_intake(api, chat_templates, su) -> None:
    models = _review()
    body, h = _start(api, models)
    _say(api, h, COUGH[0])
    out = _answer_all(api, h, models)
    assert out["action"] == "intake_complete"
    models.classifier.route = Route.NURSE_REVIEW
    out = _say(api, h, "the cough is still there")
    assert out["action"] != "intake"
    assert "intake.onset" not in _keys({"messages": out["new_messages"]})
    assert [r[0] for r in _intake_rows(su, body["id"])].count("complaint") == 1


# -- T-17: the unverified draft on the nurse console, linked after verification ------------------
def test_unverified_draft_then_linked_after_verification(api, chat_templates, su, world, factory):
    models = _review()
    body, h = _start(api, models)
    _say(api, h, COUGH[0])
    out = _answer_all(api, h, models)
    assert out["action"] == "intake_complete" and _keys(out)[-1] == "intake.complete"
    ref = _ref(su, body["id"])
    t = su.execute(
        "SELECT id, patient_id, urgency, state FROM triage_results WHERE intake_ref = %s", (ref,)
    ).fetchone()
    assert t[1] is None and t[3] == "draft"
    assert t[2] == "soon"  # mild answers never lower the nurse-review floor (review -> soon)
    nurse = factory.user("nurse")
    hn = {"Authorization": f"Bearer {nurse.token}"}
    d = next(x for x in api.get("/triage/drafts", headers=hn).json() if x["id"] == str(t[0]))
    assert d["patient"] is None and d["conversation_id"] == body["id"]
    assert d["complaint"] == COUGH[0]
    # the patient verifies in the same chat: the draft is shown linked to them
    tok = _verify(api, su, world.patients[0])
    r = api.post("/chat/conversations/current/verified", headers={**h, "X-Patient-Session": tok})
    assert r.status_code == 200 and r.json()["verified"]
    d = next(x for x in api.get("/triage/drafts", headers=hn).json() if x["id"] == str(t[0]))
    assert d["patient"]["id"] == str(world.patients[0][0])
    assert d["patient"]["linked_via"] == "conversation"
    # derived, never written: the draft row is unchanged
    assert su.execute("SELECT patient_id FROM triage_results WHERE id = %s",
                      (t[0],)).fetchone() == (None,)  # fmt: skip


# -- T-15: urgent and not verified -> verify for the same-day time ------------------------------
def _same_day(world) -> dict:  # noqa: ANN001
    return {
        "slot_id": str(world.slots[0]),
        "provider_name": "Dr Test Provider",
        "starts_at": "2031-01-01T10:00:00+05:00",
        "ends_at": "2031-01-01T10:20:00+05:00",
    }


def test_t15_urgent_unverified_verify_then_book_then_intake(
    api, chat_templates, su, world, monkeypatch
) -> None:
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [_same_day(world)])
    models = fake_models(classifier=FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer"),
                         inbound=FakeInbound("unsafe"), intent=FakeIntent("other"))  # fmt: skip
    body, h = _start(api, models)
    out = _say(api, h, "I found a lump in my breast")
    keys = _keys(out)
    # notice first, then the same-day time with "please verify" (guard B flagged the symptom
    # message: the refusal is silenced by the advice, the offer still comes; C-1, T-15)
    assert keys[-2:] == ["safety.urgent_review_notice", "chat.urgent_verify_for_same_day"]
    assert "safety.inbound_refusal" not in keys
    assert out["action"] == "escalated_urgent"
    assert out["ui"] == {"kind": "slots", "slots": [_same_day(world)]}
    assert "verify your identity" in out["messages"][-1]["text"]
    # the intake is recorded (complaint = this message) but waits behind the open offer
    assert [r[0] for r in _intake_rows(su, body["id"])] == ["complaint"]
    # booking without verification is refused; after verification it books, then the intake
    r = api.post("/chat/conversations/current/book", json={"slot_id": str(world.slots[0])},
                 headers=h)  # fmt: skip
    assert r.status_code == 401
    tok = _verify(api, su, world.patients[1])
    r = api.post("/chat/conversations/current/book", json={"slot_id": str(world.slots[0])},
                 headers={**h, "X-Patient-Session": tok})  # fmt: skip
    assert r.status_code == 200, r.text
    b = r.json()
    assert _keys({"messages": b["new_messages"]}) == ["booking.appointment_confirmed",
                                                       "intake.onset"]  # fmt: skip
    assert b["ui"] == {"kind": "options", "options": ["1", "2", "3", "4"]}
    # the answers make a draft never below the urgent floor; it carries the now-bound patient
    models.classifier.route = Route.ROUTINE
    models.inbound.label = "safe"
    _say(api, h, "4", **{"X-Patient-Session": tok})
    _say(api, h, "1", **{"X-Patient-Session": tok})
    out = _say(api, h, "1", **{"X-Patient-Session": tok})
    assert out["action"] == "intake_complete"
    row = su.execute("SELECT urgency, patient_id FROM triage_results WHERE intake_ref = %s",
                     (_ref(su, body["id"]),)).fetchone()  # fmt: skip
    assert row == ("urgent", world.patients[1][0])


def test_t15_verified_patient_gets_the_plain_same_day_offer(
    api, chat_templates, su, world, monkeypatch
) -> None:
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [_same_day(world)])
    models = fake_models(classifier=FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer"))
    body, h = _start(api, models)
    tok = _verify(api, su, world.patients[2])
    hv = {**h, "X-Patient-Session": tok}
    assert api.post("/chat/conversations/current/verified", headers=hv).status_code == 200
    out = _say(api, h, "I found a lump in my breast", **{"X-Patient-Session": tok})
    assert _keys(out)[-1] == "chat.urgent_same_day_offered"


def test_t15_falls_back_to_the_approved_offer_until_approved(
    api, chat_templates, su, world, monkeypatch
) -> None:
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [_same_day(world)])
    monkeypatch.setattr(engine_mod, "URGENT_VERIFY", "chat.not_approved_t15")  # not approved
    models = fake_models(classifier=FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer"))
    _body, h = _start(api, models)
    out = _say(api, h, "I found a lump in my breast")
    assert _keys(out)[-1] == "chat.urgent_same_day_offered"
    assert out["ui"]["kind"] == "slots" and out["action"] == "escalated_urgent"
