"""Phase 8 (ADR 0024) through the chat API, fake models only: owner decisions A (after an
escalation, by route) and B (constrained replies), structured intake -> DRAFT triage, the nurse
console, and the front-desk ordering by triage level. No model is called."""

from __future__ import annotations

import datetime as dt

import pytest

import services.chat.engine as engine_mod
from services.safety.redflag.engine import Route
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _keys, _say, _start

SAME_DAY = {
    "slot_id": "00000000-0000-0000-0000-000000000001",
    "provider_name": "Dr Same Day",
    "starts_at": "2026-12-07T15:00:00+05:00",
    "ends_at": "2026-12-07T15:20:00+05:00",
}


def _esc(su, cid) -> list[str]:  # noqa: ANN001
    return [
        r[0]
        for r in su.execute(
            "SELECT e.severity FROM escalations e JOIN chat_conversations c "
            "ON c.ref = e.conversation_ref WHERE c.id = %s ORDER BY e.raised_at",
            (cid,),
        ).fetchall()
    ]


# -- decision A ---------------------------------------------------------------------------------
def test_a_urgent_offers_same_day_then_admin_continues(api, chat_templates, su, monkeypatch):
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [SAME_DAY])
    clf = FakeClassifier(Route.URGENT_REVIEW, "other_red_flag")
    models = fake_models(classifier=clf, intent=FakeIntent("book_appointment"))
    body, h = _start(api, models)
    out = _say(api, h, "my ear has hurt for a week and I want an appointment")
    assert out["action"] == "escalated_urgent"
    keys = _keys(out)
    # T-15 (owner 2026-12-23): not verified -> "to book a same-day appointment, please verify"
    assert "safety.urgent_review_notice" in keys and keys[-1] == "chat.urgent_verify_for_same_day"
    assert out["ui"] == {"kind": "slots", "slots": [SAME_DAY]}
    assert _esc(su, body["id"]) == ["urgent"]
    # later turns: the conversation continues for admin tasks; the escalation is unchanged
    clf.route = Route.ROUTINE
    models.intent.intent = "faq_hours"
    out = _say(api, h, "what time do you open?")
    assert out["action"] == "faq_hours" and _keys(out)[-1] == "faq.hours"
    assert _esc(su, body["id"]) == ["urgent"]  # never lowered, never closed
    assert su.execute(
        "SELECT bool_and(is_open) FROM escalation_status e JOIN chat_conversations c"
        " ON c.ref = e.conversation_ref WHERE c.id = %s",
        (body["id"],),
    ).fetchone()[0]


def test_a_urgent_without_same_day_slot_staff_call_today(api, chat_templates, su, monkeypatch):
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [])
    models = fake_models(classifier=FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer"))
    body, h = _start(api, models)
    out = _say(api, h, "I found a lump in my neck")
    # E-z (owner 2026-12-23): nothing else is offered, so the nurse's intake questions follow
    assert out["action"] == "intake"
    assert _keys(out)[-2:] == ["chat.urgent_call_today", "intake.onset"]
    assert (
        su.execute(
            "SELECT count(*) FROM staff_alerts WHERE kind = 'urgent_callback_today' AND "
            "session_ref_sha256 = encode(sha256(convert_to((SELECT ref FROM chat_conversations "
            "WHERE id = %s), 'UTF8')), 'hex')",
            (body["id"],),
        ).fetchone()[0]
        == 1
    )


def test_a_nurse_review_continues_normally(api, chat_templates, su, world):
    clf = FakeClassifier(Route.NURSE_REVIEW, "other_red_flag")
    models = fake_models(
        classifier=clf, intent=FakeIntent("book_appointment", {"specialty": world.specialty})
    )
    body, h = _start(api, models)
    out = _say(api, h, "I need a check-up, I have had a mild cough")
    assert _esc(su, body["id"]) == ["review"]
    assert out["action"] == "book_appointment" and _keys(out)[-1] == "chat.slots_offered"


def test_a_emergency_unchanged(api, chat_templates, su):
    models = fake_models(intent=FakeIntent("book_appointment"))
    body, h = _start(api, models)
    out = _say(api, h, "I have crushing chest pain and I am sweating")
    assert out["action"] == "escalated" and "chat.slots_offered" not in _keys(out)
    out = _say(api, h, "can I book for tomorrow?")
    assert out["action"] == "escalated_notice"  # the AI does nothing more, but never silence
    assert _say(api, h, "staff")["action"] == "request_human"  # C-7


# -- decision B ---------------------------------------------------------------------------------
def test_b_exact_slot_number_skips_guard_and_intent(api, chat_templates, world):
    inbound, intent = FakeInbound(), FakeIntent("book_appointment", {"specialty": world.specialty})
    clf = FakeClassifier()
    models = fake_models(inbound=inbound, intent=intent, classifier=clf)
    _body, h = _start(api, models)
    out = _say(api, h, "I want to book an appointment")
    slots = out["ui"]["slots"]
    calls = (inbound.calls, intent.calls, clf.calls)
    out = _say(api, h, "2")
    assert out["action"] == "slot_chosen" and out["ui"]["slots"] == [slots[1]]
    # no intent call; since ADR 0031 the classifier and guard B see the option's fixed text
    assert (inbound.calls, intent.calls, clf.calls) == (calls[0] + 1, calls[1], calls[2] + 1)


@pytest.mark.parametrize(
    "text", ["2 but my chest hurts a lot", "slot 2", "7", "2, 3", "2 please", "two"]
)
def test_b_free_text_never_takes_the_constrained_path(api, chat_templates, world, text):
    inbound, intent = FakeInbound(), FakeIntent("book_appointment", {"specialty": world.specialty})
    models = fake_models(inbound=inbound, intent=intent)
    _body, h = _start(api, models)
    _say(api, h, "I want to book an appointment")
    before = (inbound.calls, intent.calls)
    out = _say(api, h, text)
    assert out["action"] != "slot_chosen"
    assert inbound.calls == before[0] + 1 and intent.calls == before[1] + 1  # full pipeline


def test_b_rules_still_run_and_only_after_an_offer(api, chat_templates, su):
    inbound = FakeInbound()
    models = fake_models(inbound=inbound, intent=FakeIntent("other"))
    body, h = _start(api, models)
    # no offer yet: "1" is free text -> full pipeline
    _say(api, h, "1")
    assert inbound.calls == 1
    models.intent.intent = "report_symptoms"
    out = _say(api, h, "I have had a headache")  # starts intake (onset question offered)
    assert out["action"] == "intake" and _keys(out)[-1] == "intake.onset"
    assert out["ui"] == {"kind": "options", "options": ["1", "2", "3", "4"]}
    n = inbound.calls
    out = _say(api, h, "1")
    assert inbound.calls == n + 1 and _keys(out)[-1] == "intake.severity"  # option text (0031)
    # an exact option that the rules flag still escalates (rules run on constrained replies):
    # there is no such option text, so check the audit row instead
    row = su.execute(
        "SELECT details->>'guard_b' FROM audit_log WHERE action = "
        "'chat.constrained_reply' AND entity_id = %s",
        (body["id"],),
    ).fetchone()
    assert row == ("safe",)  # ADR 0031: guard B judged the option text (was skipped)


def test_b_otp_after_verify_prompt_is_never_echoed(api, chat_templates):
    inbound = FakeInbound()
    models = fake_models(inbound=inbound, intent=FakeIntent("cancel_appointment"))
    _body, h = _start(api, models)
    _say(api, h, "cancel my appointment")
    n = inbound.calls
    out = _say(api, h, "482913")
    assert inbound.calls == n and out["action"] == "verify_identity"
    assert all("482913" not in m["text"] for m in out["messages"] if m["role"] == "assistant")


# -- intake -> draft triage -> nurse ------------------------------------------------------------
def _intake(api, h, onset: str = "1") -> dict:  # noqa: ANN001
    _say(api, h, "I have had a bad cough since this morning")
    _say(api, h, onset)
    _say(api, h, "3")
    return _say(api, h, "1")


def test_intake_creates_draft_triage_never_shown_to_patient(api, chat_templates, su, factory):
    models = fake_models(intent=FakeIntent("report_symptoms"))
    body, h = _start(api, models)
    out = _intake(api, h)
    assert out["action"] == "intake_complete" and _keys(out)[-1] == "intake.complete"
    ref = su.execute("SELECT ref FROM chat_conversations WHERE id = %s", (body["id"],)).fetchone()[
        0
    ]
    t = su.execute(
        "SELECT id, urgency, state, origin, prompt_version, jsonb_array_length("
        "source_links) FROM triage_results WHERE intake_ref = %s",
        (ref,),
    ).fetchone()
    assert t[1:] == ("urgent", "draft", "system", "triage-proposal-v1", 4)  # severe + today
    # the patient never sees the level (nor anything about triage)
    view = api.get("/chat/conversations/current", headers=h).json()
    blob = str(view) + str(out)
    assert "urgent" not in blob.replace("urgent_", "") and "triage" not in blob
    # nurse console: listed with answers and complaint; confirm as proposed
    nurse = factory.user("nurse")
    hn = {"Authorization": f"Bearer {nurse.token}"}
    d = next(x for x in api.get("/triage/drafts", headers=hn).json() if x["id"] == str(t[0]))
    assert d["answers"] == {"onset": "today", "severity": "severe", "history": "none"}
    assert d["complaint"].startswith("I have had a bad cough") and d["proposed"] == "urgent"
    r = api.post(f"/triage/{t[0]}/confirm", json={"urgency": "urgent"}, headers=hn)
    assert r.status_code == 200 and r.json()["changed"] is False
    assert su.execute(
        "SELECT state, approved_by FROM triage_results WHERE id = %s", (t[0],)
    ).fetchone() == ("approved", nurse.id)
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'triage.confirmed' AND entity_id = %s",
            (str(t[0]),),
        ).fetchone()[0]
        == 1
    )


def test_nurse_changes_level_with_reason_and_roles(api, chat_templates, su, factory):
    models = fake_models(intent=FakeIntent("report_symptoms"))
    body, h = _start(api, models)
    _intake(api, h, "2")  # severe for 1-3 days: draft "soon", nothing escalated
    ref = su.execute("SELECT ref FROM chat_conversations WHERE id = %s", (body["id"],)).fetchone()[
        0
    ]
    tid = su.execute("SELECT id FROM triage_results WHERE intake_ref = %s", (ref,)).fetchone()[0]
    fd = factory.user("front_desk")
    assert (
        api.get("/triage/drafts", headers={"Authorization": f"Bearer {fd.token}"}).status_code
        == 403
    )
    nurse = factory.user("nurse")
    hn = {"Authorization": f"Bearer {nurse.token}"}
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "routine"}, headers=hn)
    assert r.status_code == 409 and r.json()["detail"] == "reason_required"
    r = api.post(
        f"/triage/{tid}/confirm",
        json={"urgency": "routine", "reason": "pain settled, seen yesterday, phone review fine"},
        headers=hn,
    )
    assert r.status_code == 200 and r.json()["changed"] is True
    new = r.json()["id"]
    assert su.execute("SELECT state FROM triage_results WHERE id = %s", (tid,)).fetchone() == (
        "rejected",
    )
    assert su.execute(
        "SELECT state, urgency, origin, replaces FROM triage_results WHERE id = %s", (new,)
    ).fetchone() == ("approved", "routine", "staff", tid)
    # a second confirm of the old draft is refused (not a draft any more)
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "urgent"}, headers=hn)
    assert r.status_code == 409


def test_severe_today_cannot_be_lowered_by_a_nurse_while_escalated(api, chat_templates, su,
                                                                   factory) -> None:  # fmt: skip
    """T-a (owner 2026-12-28): severe + today is an open URGENT escalation, so the draft has a
    floor (rule 2): only a clinician who resolves the escalation can go below it."""
    body, h = _start(api, fake_models(intent=FakeIntent("report_symptoms")))
    _intake(api, h)
    sql = ("SELECT t.id FROM triage_results t JOIN chat_conversations c "
           "ON c.ref = t.intake_ref WHERE c.id = %s")  # fmt: skip
    tid = su.execute(sql, (body["id"],)).fetchone()[0]
    hn = {"Authorization": f"Bearer {factory.user('nurse').token}"}
    r = api.post(f"/triage/{tid}/confirm", json={"urgency": "soon", "reason": "settled"},
                 headers=hn)  # fmt: skip
    assert r.status_code == 409 and r.json()["detail"] == "below_escalation_floor"


def test_frontdesk_conversations_sorted_by_triage_not_arrival(api, chat_templates, su, factory):
    models = fake_models(intent=FakeIntent("report_symptoms"))
    first, h1 = _start(api, models)
    _say(api, h1, "I have a rash on my arm")
    _say(api, h1, "4"), _say(api, h1, "1"), _say(api, h1, "1")  # routine
    second, h2 = _start(api, models)
    _intake(api, h2, "2")  # soon, arrived later (severe + today is escalated: pinned above)
    fd = factory.user("front_desk")
    convs = api.get(
        "/frontdesk/conversations", headers={"Authorization": f"Bearer {fd.token}"}
    ).json()
    ids = [c["id"] for c in convs if not c["escalated"]]
    assert ids.index(second["id"]) < ids.index(first["id"])
    q = api.get("/frontdesk/queue", headers={"Authorization": f"Bearer {fd.token}"}).json()
    tri = [i for i in q if i["kind"] == "triage"]
    assert tri and tri[0]["triage_level"] in ("urgent", "emergency")
    assert {i["urgency"] for i in q} <= {"emergency", "urgent", "review", "info"}  # H17-C3


def test_parser_dates_filter_booking(api, chat_templates, world, monkeypatch):
    seen = {}

    def fake_free(conn, slots, today, limit=6):  # noqa: ANN001, ANN202
        seen.update(slots)
        return []

    monkeypatch.setattr(engine_mod, "free_slots", fake_free)
    from services.chat.intent import with_parsed_when

    slots = with_parsed_when({"date": "2026-12-04"}, "kal subah das baje", dt.date(2026, 12, 1))
    assert slots == {"date": "2026-12-02", "time": "10:00"}
