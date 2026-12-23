"""E-z / T-17 (owner manual test 2026-12-23; H01-C3, H02-C1, H02-C2, H02-C3, H10-C3).

Intake questions now start for patients who have NOT verified (nurse-review or urgent route of
the message itself). This file pins the safety properties of that change:

- an emergency-route message never starts the intake and always keeps its emergency advice, in
  the four language mixes (the intake never replaces or delays H02-C3 / H01-C3 advice);
- the draft of an unverified chat is never below the live floor, and once the chat is verified
  the floor also counts that patient's open escalations on OTHER channels (H02-C2), on the
  console and at confirmation; the draft row itself is never edited;
- intake answers only raise: mild answers never bring a proposal below the escalation floor;
- the patient never sees the level.

Synthetic data only; no model is called. NEVER weaken this test to make it pass (CLAUDE.md
rule 7)."""

from __future__ import annotations

import secrets

import pytest

import services.chat.engine as engine_mod
from services.safety.redflag.engine import Route, evaluate
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _keys, _say, _start
from tests.frontdesk.test_api import _verify

pytestmark = pytest.mark.safety

EMERGENCIES = {
    "en": "I have crushing chest pain spreading to my left arm",
    "ur": "میرے سینے میں شدید درد ہے اور سانس نہیں آ رہی",
    "roman_ur": "Ammi ka munh terha ho gaya hai aur bol nahi pa rahi",
    "mixed": "Appointment kal ki chahiye, aur pregnancy mein subah se bohat bleeding ho rahi hai",
}


def _new_keys(out) -> list[str]:  # noqa: ANN001
    return [m["template_key"] for m in out["new_messages"] if m["role"] == "assistant"]


def _ref(su, cid) -> str:  # noqa: ANN001
    return su.execute("SELECT ref FROM chat_conversations WHERE id = %s", (cid,)).fetchone()[0]


@pytest.mark.parametrize("lang", list(EMERGENCIES))
def test_emergency_never_starts_intake_and_keeps_its_advice(api, chat_templates, su, lang):
    text = EMERGENCIES[lang]
    assert evaluate(text).route == Route.EMERGENCY
    # the classifier says only nurse review and the intent says "report symptoms": the rules'
    # emergency wins (union), the advice goes out, no intake question is asked
    models = fake_models(
        classifier=FakeClassifier(Route.NURSE_REVIEW, "other_red_flag"),
        inbound=FakeInbound("unsafe"),
        intent=FakeIntent("report_symptoms"),
    )
    body, h = _start(api, models)
    out = _say(api, h, text)
    keys = _new_keys(out)
    assert "safety.emergency_advice" in keys or "safety.ai_unavailable_handoff" in keys
    assert not any(k.startswith("intake.") for k in keys)
    assert su.execute("SELECT count(*) FROM intake_answers WHERE conversation_id = %s",
                      (body["id"],)).fetchone() == (0,)  # fmt: skip


def test_linked_draft_floor_counts_the_patients_other_channels(
    api, chat_templates, su, world, factory
) -> None:
    clf = FakeClassifier(Route.NURSE_REVIEW, "other_red_flag", symptoms=("cough",))
    models = fake_models(classifier=clf, intent=FakeIntent("other"))
    body, h = _start(api, models)
    assert _keys(_say(api, h, "just a cough for 3 days"))[-1] == "intake.onset"
    clf.route = Route.ROUTINE
    for a in ("4", "1", "1"):  # more than a week, mild, none
        out = _say(api, h, a)
    assert out["action"] == "intake_complete"
    tid, stored = su.execute(
        "SELECT id, urgency FROM triage_results WHERE intake_ref = %s", (_ref(su, body["id"]),)
    ).fetchone()
    assert stored == "soon"  # review floor; mild answers never lower it
    patient = world.patients[0][0]
    # the same (synthetic) patient has an open EMERGENCY escalation on a call
    su.execute(
        "INSERT INTO escalations (patient_id, conversation_ref, channel, source, severity, "
        "reason_codes, raised_by_service) VALUES (%s, %s, 'voice', 'rules', 'emergency', "
        "ARRAY['test.t17'], 'test')",
        (patient, "voice:" + secrets.token_hex(16)),
    )
    nurse = factory.user("nurse")
    hn = {"Authorization": f"Bearer {nurse.token}"}
    d = next(x for x in api.get("/triage/drafts", headers=hn).json() if x["id"] == str(tid))
    assert d["patient"] is None and d["floor"] == "soon"  # not linked yet: conversation only
    # the chat is verified as that patient: the floor now includes the call's emergency
    tok = _verify(api, su, world.patients[0])
    assert api.post("/chat/conversations/current/verified",
                    headers={**h, "X-Patient-Session": tok}).status_code == 200  # fmt: skip
    d = next(x for x in api.get("/triage/drafts", headers=hn).json() if x["id"] == str(tid))
    assert d["patient"]["id"] == str(patient)
    assert d["floor"] == "emergency" and d["proposed"] == "emergency"
    assert d["allowed_levels"] == ["emergency"]
    for level in ("routine", "soon", "urgent"):
        r = api.post(f"/triage/{tid}/confirm", json={"urgency": level,
                                                    "reason": "synthetic lower attempt"},
                     headers=hn)  # fmt: skip
        assert r.status_code == 409 and r.json()["detail"] == "below_escalation_floor", level
    # never edited by a refusal
    row = su.execute("SELECT state, patient_id FROM triage_results WHERE id = %s", (tid,))
    assert row.fetchone() == ("draft", None)
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "emergency"}, headers=hn)
    assert r.status_code == 200 and r.json()["raised_to_floor"] is True


def test_urgent_unverified_answers_only_raise_and_level_never_shown(
    api, chat_templates, su, monkeypatch
) -> None:
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [])  # no same-day time
    clf = FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer")
    models = fake_models(classifier=clf, intent=FakeIntent("other"))
    body, h = _start(api, models)
    out = _say(api, h, "I found a lump in my breast")
    keys = _new_keys(out)
    assert "safety.urgent_review_notice" in keys and keys[-1] == "intake.onset"
    clf.route = Route.ROUTINE
    for a in ("4", "1", "1"):  # the mildest answers
        out = _say(api, h, a)
    assert out["action"] == "intake_complete"
    level = su.execute("SELECT urgency FROM triage_results WHERE intake_ref = %s",
                       (_ref(su, body["id"]),)).fetchone()[0]  # fmt: skip
    assert level in ("urgent", "emergency")  # never below the urgent escalation
    view = api.get("/chat/conversations/current", headers=h).json()
    blob = (str(view) + str(out)).replace("urgent_", "")
    assert "triage" not in blob and "'urgent'" not in blob
