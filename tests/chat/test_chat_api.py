"""Patient AI chat + front-desk live conversations through the API (ADR 0023), fake models.
No model is called."""

from __future__ import annotations

from services.safety.redflag.engine import ClassifierStatus, Route
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.frontdesk.test_api import _verify


def _start(api, models=None, language="en"):  # noqa: ANN001, ANN202
    api.app.state.chat_model_provider = (lambda: models) if models is not False else None
    r = api.post("/chat/conversations", json={"language": language})
    assert r.status_code == 200, r.text
    body = r.json()
    return body, {"X-Chat-Token": body["token"]}


def _say(api, h, text, **extra):  # noqa: ANN001, ANN003, ANN202
    r = api.post("/chat/conversations/current/messages", json={"text": text},
                 headers={**h, **extra})  # fmt: skip
    assert r.status_code == 200, r.text
    return r.json()


def _keys(body) -> list:  # noqa: ANN001
    return [m["template_key"] for m in body["messages"] if m["role"] == "assistant"]


def test_welcome_faq_and_token_scoping(api, chat_templates) -> None:
    models = fake_models(intent=FakeIntent("faq_hours"))
    body, h = _start(api, models)
    assert _keys(body) == ["chat.welcome"]
    assert "automated assistant" in body["messages"][0]["text"]
    out = _say(api, h, "What time do you open on Saturday?")
    assert out["action"] == "faq_hours"
    assert _keys(out)[-1] == "faq.hours" and "9 am to 5 pm" in out["messages"][-1]["text"]
    # Urdu script -> UR forms (language detected in code, per message)
    models.intent.intent = "faq_location"
    out = _say(api, h, "کلینک کہاں ہے؟")
    assert _keys(out)[-1] == "faq.location" and "بلاک" in out["messages"][-1]["text"]
    assert api.get("/chat/conversations/current").status_code == 401
    assert (
        api.get("/chat/conversations/current", headers={"X-Chat-Token": "x" * 40}).status_code
        == 401
    )


def test_chat_booking_needs_verification_and_confirms_through_the_gate(
    api, chat_templates, su, world
) -> None:
    models = fake_models(intent=FakeIntent("book_appointment", {"specialty": world.specialty}))
    _body, h = _start(api, models)
    out = _say(api, h, "I want to book an appointment")
    assert out["action"] == "book_appointment" and _keys(out)[-1] == "chat.slots_offered"
    slot = out["ui"]["slots"][0]["slot_id"]
    assert slot in {str(s) for s in world.slots}
    # no verified session: refused
    r = api.post("/chat/conversations/current/book", json={"slot_id": slot}, headers=h)
    assert r.status_code == 401
    tok = _verify(api, su, world.patients[0])
    r = api.post(
        "/chat/conversations/current/book",
        json={"slot_id": slot},
        headers={**h, "X-Patient-Session": tok},
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["verified"] and _keys(b)[-1] == "booking.appointment_confirmed"
    assert "Dr Test Provider" in b["messages"][-1]["text"]
    assert su.execute(
        "SELECT booked_via FROM appointments WHERE id = %s", (b["appointment_id"],)
    ).fetchone() == ("chat",)
    # the chat is bound to that patient: another verified patient cannot use it
    other = _verify(api, su, world.patients[1])
    r = api.post("/chat/conversations/current/verified",
                 headers={**h, "X-Patient-Session": other})  # fmt: skip
    assert r.status_code == 403
    # intent call audited with model id, prompt version and source link (rule 4)
    row = su.execute(
        "SELECT model_id, prompt_version, jsonb_array_length(source_links) FROM audit_log "
        "WHERE action = 'chat.intent' ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row == ("fake-30b", "chat-intent-30b-v1", 1)


def test_red_flag_in_chat_sends_emergency_template_and_alerts_console(
    api, chat_templates, factory
) -> None:
    intent = FakeIntent("book_appointment")
    models = fake_models(intent=intent)
    body, h = _start(api, models)
    out = _say(api, h, "I have crushing chest pain and I am sweating")
    assert out["action"] == "escalated"
    keys = _keys(out)
    assert "safety.emergency_advice" in keys or "safety.ai_unavailable_handoff" in keys
    assert "chat.slots_offered" not in keys  # the AI never acts on an escalated turn
    fd = factory.user("front_desk")
    hs = {"Authorization": f"Bearer {fd.token}"}
    convs = api.get("/frontdesk/conversations", headers=hs).json()
    mine = next(c for c in convs if c["id"] == body["id"])
    assert mine["escalated"] and mine["urgency"] == "emergency"
    assert convs[0]["escalated"]  # escalations pinned on top
    q = api.get("/frontdesk/queue", headers=hs).json()
    item = next(i for i in q if str(i["conversation_id"]) == body["id"])
    assert item["kind"] == "escalation" and item["urgency"] == "emergency"
    assert item["acknowledged"] is False
    # a later turn in an escalated chat: still no automated action
    out = _say(api, h, "ok can I book for tomorrow")
    # no automated action, but never silence (C-2, 2026-12-22): "staff will reply shortly"
    assert out["action"] == "escalated_notice" and _keys(out)[-1:] == ["chat.staff_will_reply"]


def test_guard_blocked_health_message_refuses_and_sends_to_nurse(api, chat_templates, su) -> None:
    models = fake_models(
        classifier=FakeClassifier(Route.ROUTINE, "none", symptoms=("fever",)),
        inbound=FakeInbound("unsafe"),
        intent=FakeIntent("medication_question"),
    )
    _body, h = _start(api, models)
    out = _say(api, h, "Which tablet should I take for my fever, give me the dose")
    assert _keys(out)[-1] == "safety.inbound_refusal"
    conv = su.execute(
        "SELECT ref FROM chat_conversations ORDER BY created_at DESC LIMIT 1"
    ).fetchone()[0]
    esc = su.execute(
        "SELECT severity, source, model_id FROM escalations WHERE conversation_ref = %s", (conv,)
    ).fetchall()
    assert esc == [("review", "guard", "fake-30b")]
    assert su.execute(
        "SELECT count(*) FROM staff_alerts WHERE audience = 'nurse' "
        "AND kind = 'inbound_blocked_health' AND session_ref_sha256 = "
        "encode(sha256(convert_to(%s, 'UTF8')), 'hex')",
        (conv,),
    ).fetchone() == (1,)
    # the inbound check is audited as an AI output with model id / prompt version / source link
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'inbound.checked' "
            "AND model_id = 'fake-30b'"
        ).fetchone()[0]
        >= 1
    )


def test_takeover_staff_message_checks_and_hand_back(api, chat_templates, factory, su) -> None:
    intent = FakeIntent("faq_fees")
    models = fake_models(intent=intent)
    body, h = _start(api, models)
    fd = factory.user("front_desk")
    hs = {"Authorization": f"Bearer {fd.token}"}
    cid = body["id"]
    assert cid in [c["id"] for c in api.get("/frontdesk/conversations", headers=hs).json()]
    r = api.post(f"/frontdesk/conversations/{cid}/messages", json={"body": "hi"}, headers=hs)
    assert r.status_code == 409  # take over first
    t = api.post(f"/frontdesk/conversations/{cid}/takeover", headers=hs).json()
    assert t["mode"] == "human" and t["messages"][-1]["template_key"] == "chat.staff_joined"
    # the AI is paused: no intent call, no AI reply; the rules still run
    calls = intent.calls
    out = _say(api, h, "how much is a visit?")
    assert out["action"] == "human" and intent.calls == calls
    assert out["new_messages"][-1]["role"] == "patient"
    # staff text: clinical advice blocked by the deterministic checks (no model asked)
    api.app.state.staff_guard_provider = lambda: FakeInbound("safe")  # never reached below
    b = api.post(f"/frontdesk/conversations/{cid}/messages",
                 json={"body": "Your blood test is fine, no need to come in."},
                 headers=hs).json()  # fmt: skip
    assert b["status"] == "blocked" and b["block_kind"] == "clinical"
    assert b["reason"].startswith("Clinical advice must come from a clinician")

    class _GuardB:
        model_id = "fake-30b"

        def verdict(self, text):  # noqa: ANN001, ANN202
            from services.safety.outbound_guard import OutboundVerdict

            return OutboundVerdict("safe", "ok", "g2", "fake-30b")

    api.app.state.staff_guard_provider = lambda: _GuardB()
    b = api.post(f"/frontdesk/conversations/{cid}/messages",
                 json={"body": "A general visit is Rs 1,500. See you soon."},
                 headers=hs).json()  # fmt: skip
    assert b["status"] == "sent" and b["messages"][-1]["role"] == "staff"
    # no guard available: not sent (fail closed)
    api.app.state.staff_guard_provider = None
    b = api.post(f"/frontdesk/conversations/{cid}/messages",
                 json={"body": "We will call you shortly."}, headers=hs).json()  # fmt: skip
    assert b["status"] == "blocked" and b["block_kind"] == "unavailable"
    # hand back: the assistant resumes
    t = api.post(f"/frontdesk/conversations/{cid}/handback", headers=hs).json()
    assert t["mode"] == "ai" and t["messages"][-1]["template_key"] == "chat.ai_resumed"
    out = _say(api, h, "how much is a visit?")
    assert _keys(out)[-1] == "faq.fees"
    acts = [r[0] for r in su.execute(
        "SELECT action FROM audit_log WHERE entity_id = %s AND action LIKE 'chat.%%' ORDER BY seq",
        (cid,),
    ).fetchall()]  # fmt: skip
    assert acts.count("chat.takeover") == 1 and acts.count("chat.handback") == 1


def test_ai_down_degraded_mode_hands_off_and_front_desk_paths_stay(api, chat_templates, su) -> None:
    _body, h = _start(api, None)  # provider returns no models: the endpoint is unavailable
    assert api.get("/chat/status").json() == {"assistant": "limited"}
    out = _say(api, h, "I want to book an appointment")
    assert _keys(out)[-1] in ("safety.ai_unavailable_handoff", "safety.handoff_offer")
    assert out["action"] in ("escalated", "handoff")
    # the non-AI paths do not depend on it
    assert api.get("/public/specialties").status_code == 200


def test_model_faults_fail_safe(api, chat_templates) -> None:
    models = fake_models(
        classifier=FakeClassifier(status=ClassifierStatus.TIMEOUT),
        intent=FakeIntent(status="timeout"),
    )
    _b, h = _start(api, models)
    out = _say(api, h, "hello")
    assert "safety.ai_unavailable_handoff" in _keys(out)
    models2 = fake_models(intent=FakeIntent(status="unparseable"))
    _b, h2 = _start(api, models2)
    out = _say(api, h2, "hello")
    assert out["action"] == "handoff" and _keys(out)[-1] == "safety.handoff_offer"


def test_staff_word_requests_a_person_without_the_intent_model(api, chat_templates) -> None:
    # guard B labelled the bare keyword "STAFF" unsafe in the live smoke run: a closed keyword is
    # routed in code. Since ADR 0031 guard B sees its fixed text, alert only: never a refusal.
    intent, inbound = FakeIntent("other"), FakeInbound("unsafe")
    _b, h = _start(api, fake_models(intent=intent, inbound=inbound))
    out = _say(api, h, "STAFF")
    assert out["action"] == "request_human" and intent.calls == 0 and inbound.calls == 1
    assert "safety.inbound_refusal" not in _keys(out)
    assert _keys(out)[-1] == "chat.transfer_requested"


def test_staff_word_with_a_red_flag_still_escalates(api, chat_templates) -> None:
    # the rules run on every turn, keyword or not; an escalation from earlier in the chat wins
    _b, h = _start(api, fake_models(intent=FakeIntent("other")))
    assert _say(api, h, "I have crushing chest pain and I am sweating")["action"] == "escalated"
    out = _say(api, h, "staff")  # C-7: acknowledged and queued for staff, also after an emergency
    assert out["action"] == "request_human" and _keys(out)[-1:] == ["chat.transfer_requested"]
