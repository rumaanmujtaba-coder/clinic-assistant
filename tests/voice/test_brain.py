"""The voice brain (ADR 0026) on Postgres with fake models: the chat engine on the voice channel,
call events, partial-transcript rules, spoken utterances only after the gate. No model is called.
"""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.safety.gate import GateDecision
from services.safety.redflag.engine import Route
from services.voice.brain import VoiceBrain, extract_slots
from tests.chat.fixtures import FakeClassifier, FakeIntent, fake_models


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _brain(conn, models=None, language="en") -> VoiceBrain:  # noqa: ANN001
    conv, _tok = create_conversation(conn, language, channel="voice")
    return VoiceBrain(conn, conv, models or fake_models())


def _keys(utts) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in utts]


def _events(su, brain) -> list[str]:  # noqa: ANN001
    return [r[0] for r in su.execute(
        "SELECT kind FROM voice_call_events WHERE conversation_id = %s ORDER BY id",
        (brain.conv.id,)).fetchall()]  # fmt: skip


def test_voice_conversation_ref_and_channel(conn, su) -> None:
    b = _brain(conn)
    assert b.conv.ref.startswith("voice:") and b.conv.channel == "voice"
    with pytest.raises(psycopg.errors.CheckViolation):
        su.execute("INSERT INTO chat_conversations (ref, token_sha256, language, channel) VALUES "
                   "(%s, %s, 'en', 'voice')", ("chat:" + "a" * 32, "b" * 64))  # fmt: skip


def test_disclosure_en_then_ur_with_cache_plan(conn, su) -> None:
    b = _brain(conn)
    utts = b.disclosure()
    # ADR 0041: the short first sentence; the consent question is asked separately
    assert _keys(utts) == ["voice.disclosure_intro", "voice.disclosure_intro"]
    assert [u.language for u in utts] == ["en", "ur"]
    assert all(u.version and u.content_sha256 and u.slots == {} for u in utts)
    assert "automated booking assistant" in utts[0].text and "ख़ुदकार" in utts[1].text  # TTS forms
    assert _events(su, b) == ["disclosure_played"]
    # every utterance is a gate-passed, recorded voice message
    n = su.execute("SELECT count(*) FROM patient_messages WHERE id = ANY(%s) AND channel = "
                   "'voice'", ([u.message_id for u in utts],)).fetchone()[0]  # fmt: skip
    assert n == 2


def test_consent_given_and_declined(conn, su) -> None:
    b = _brain(conn)
    assert _keys(b.consent(True, "key", "ur")) == ["voice.menu"]
    assert _events(su, b) == ["consent_given", "language_chosen"]
    detail = su.execute("SELECT detail FROM voice_call_events WHERE conversation_id = %s AND "
                        "kind = 'consent_given'", (b.conv.id,)).fetchone()[0]  # fmt: skip
    assert detail == {"method": "key", "language": "ur"}
    b2 = _brain(conn)
    assert _keys(b2.consent(False, "speech", "en")) == [
        "voice.consent_declined",
        "voice.keypad_menu",
    ]
    assert su.execute("SELECT count(*) FROM audit_log WHERE action = 'voice.consent_declined' AND "
                      "entity_id = %s", (str(b2.conv.id),)).fetchone()[0] == 1  # fmt: skip


def test_call_events_append_only_and_consent_needs_method(conn, su) -> None:
    b = _brain(conn)
    b.event("call_started")
    with pytest.raises(psycopg.errors.RaiseException):
        su.execute("INSERT INTO voice_call_events (conversation_id, kind) VALUES (%s, "
                   "'consent_given')", (b.conv.id,))  # fmt: skip
    with pytest.raises(psycopg.Error):
        su.execute("UPDATE voice_call_events SET kind = 'call_ended' WHERE conversation_id = %s",
                   (b.conv.id,))  # fmt: skip
    chat, _ = create_conversation(conn, "en")
    with pytest.raises(psycopg.errors.RaiseException):
        su.execute("INSERT INTO voice_call_events (conversation_id, kind) VALUES (%s, "
                   "'call_started')", (chat.id,))  # fmt: skip


def test_partial_emergency_acts_before_the_final(conn, su) -> None:
    b = _brain(conn)
    b.consent(True, "key", "en")
    turn = b.partial("I have crushing chest pain and I am", "en")
    assert turn.raised_emergency and turn.emergency
    assert _keys(turn.utterances) == ["safety.emergency_advice", "safety.handoff_offer"]
    assert su.execute("SELECT severity FROM escalations WHERE conversation_ref = %s",
                      (b.conv.ref,)).fetchone()[0] == "emergency"  # fmt: skip
    assert "emergency_interrupt" in _events(su, b)
    # the final of the same turn: the full pipeline runs, nothing is repeated, the latch holds
    final = b.final("I have crushing chest pain and I am sweating")
    assert final.emergency and not final.raised_emergency and final.utterances == []
    # staff request during the emergency keeps the emergency severity on the alert
    assert _keys(b.request_staff("key", "en")) == ["voice.transfer"]
    assert su.execute("SELECT severity FROM staff_alerts WHERE kind = 'voice_staff_requested' "
                      "ORDER BY created_at DESC LIMIT 1").fetchone()[0] == "emergency"  # fmt: skip


def test_partial_without_red_flag_says_nothing(conn) -> None:
    b = _brain(conn)
    turn = b.partial("I would like to book an", "en")
    assert turn.utterances == [] and turn.route == "routine" and not turn.emergency


def test_final_faq_and_voice_booking(conn, su, world) -> None:
    models = fake_models(intent=FakeIntent("faq_hours"))
    b = _brain(conn, models)
    b.consent(True, "key", "en")
    assert _keys(b.final("when are you open?").utterances) == ["faq.hours"]
    models.intent.intent, models.intent.slots = "book_appointment", {"specialty": world.specialty}
    # ADR 0032 (owner 2026-12-22): identity FIRST, then up to 3 free times with their doctor
    turn = b.final("I want to book an appointment")
    assert _keys(turn.utterances) == ["voice.identity_ask_id"]
    assert turn.pending == ("slots", {"query": {"specialty": world.specialty}})
    b.verified = b.conv.patient_id = world.patients[0][0]  # as after identity
    turn = b.final("I want to book an appointment")
    assert _keys(turn.utterances) == [
        "voice.slot_choice_1", "voice.slot_choice_2", "voice.slot_choice_3", "voice.slots_choose"
    ]  # fmt: skip
    u = turn.utterances[0]
    assert set(u.slots) == {"provider", "appt_date", "appt_time"} and u.version
    assert u.content_sha256 and u.slots["appt_time"] in u.text and "Dr Test Provider" in u.text
    # "1" (key or speech) = option 1: a constrained reply -> the read-back before booking
    calls = models.intent.calls
    turn = b.final("1")
    assert _keys(turn.utterances) == ["voice.booking_confirm"] and models.intent.calls == calls
    assert turn.action == "confirm_asked"


def test_own_appointments_need_identity_first(conn) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("cancel_appointment")))
    turn = b.final("cancel my appointment")
    assert _keys(turn.utterances) == ["voice.identity_ask_id"]
    assert turn.pending == ("appointments", {})


def test_menu_when_not_understood(conn) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("other")))
    assert _keys(b.final("hmm").utterances) == [
        "voice.not_understood"
    ]  # U-2: a short line, not the menu


def test_not_understood_falls_back_to_the_approved_did_not_catch_that(conn, monkeypatch) -> None:  # noqa: ANN001, E501
    """Guard B refused voice.not_understood at approval (2026-12-24); until a wording is
    approved the caller hears the approved voice.repeat (owner decision, no override)."""
    b = _brain(conn, fake_models(intent=FakeIntent("other")))
    send = b.send

    def refuse(key, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if key == "voice.not_understood":  # as the gate answers for an unapproved template
            return GateDecision(False, "template.not_approved")
        return send(key, *a, **kw)

    monkeypatch.setattr(b, "send", refuse)
    assert _keys(b.final("hmm").utterances) == ["voice.repeat"]


def test_classifier_urgent_on_final(conn, su) -> None:
    clf = FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer")
    b = _brain(conn, fake_models(classifier=clf, intent=FakeIntent("other")))
    keys = _keys(b.final("there is a lump in my neck").utterances)
    assert keys[0] == "safety.urgent_review_notice"


def test_repeat_on_suspect(conn, su) -> None:
    b = _brain(conn)
    assert _keys(b.repeat("ur")) == ["voice.repeat"]
    assert _events(su, b) == ["asr_suspect"]


def test_extract_slots() -> None:
    form = "अगली ख़ाली अपॉइंटमेंट {appt_date} को {appt_time} बजे है। ये वक़्त"
    text = "अगली ख़ाली अपॉइंटमेंट दस दिसंबर को नौ बज कर बीस मिनट बजे है। ये वक़्त"
    assert extract_slots(form, text) == {"appt_date": "दस दिसंबर", "appt_time": "नौ बज कर बीस मिनट"}
    assert extract_slots("Hello.", "Hello.") == {}
    assert extract_slots("Hello {x}.", "Goodbye 3.") is None


# -- ADR 0030 (owner manual testing 2026-12-22) -------------------------------------------------
def test_unclear_audio_is_recorded_for_staff_only_and_never_in_history(conn, su) -> None:
    from services.chat.engine import messages

    b = _brain(conn)
    b.consent(True, "key", "en")
    turn = b.unclear("It's a very good thing.", "en", ["no_speech"])
    assert turn.utterances == [] and not turn.emergency
    staff = [m for m in messages(conn, b.conv.id, staff=True) if m["role"] == "patient"]
    assert staff[-1]["text"] == "It's a very good thing." and staff[-1]["unclear"] is True
    assert all(m["text"] != "It's a very good thing." for m in messages(conn, b.conv.id))
    assert "It's a very good thing." not in b._ctx("en").history + [""]
    assert _events(su, b)[-1] == "asr_suspect"
    with pytest.raises(psycopg.errors.CheckViolation):
        su.execute("INSERT INTO chat_messages (conversation_id, role, body_text, asr_suspect) "
                   "VALUES (%s, 'assistant', 'x', true)", (b.conv.id,))  # fmt: skip


def test_unclear_audio_still_runs_the_rules(conn) -> None:
    b = _brain(conn)
    b.consent(True, "key", "en")
    turn = b.unclear("I have crushing chest pain", "en", ["low_confidence"])
    assert turn.emergency and _keys(turn.utterances)[0] == "safety.emergency_advice"


def test_staff_hold_falls_back_to_the_approved_transfer_until_approved(conn, su) -> None:
    b = _brain(conn)
    keys = _keys(b.staff_hold("en"))
    approved = su.execute(
        "SELECT count(*) FROM templates t JOIN template_versions v ON v.template_id = t.id "
        "WHERE t.key = 'voice.staff_hold'").fetchone()[0]  # fmt: skip
    assert keys == (["voice.staff_hold"] if approved else ["voice.transfer"])
    assert _events(su, b)[-1] == "staff_hold"


def test_staff_unavailable_goes_on_the_callback_queue(conn, su) -> None:
    b = _brain(conn)
    assert _keys(b.keypad_menu("en", "staff_unavailable")) == ["voice.keypad_menu"]
    n = su.execute("SELECT count(*) FROM staff_alerts WHERE kind = 'voice_staff_unavailable' AND "
                   "session_ref_sha256 = encode(sha256(convert_to(%s, 'UTF8')), 'hex')",
                   (b.conv.ref,)).fetchone()[0]  # fmt: skip
    assert n == 1


def test_staff_key_is_shown_to_staff(conn, su) -> None:
    from services.chat.engine import messages

    b = _brain(conn)
    b.staff_key("5")
    assert messages(conn, b.conv.id, staff=True)[-1]["text"] == "[key 5]"
    assert _events(su, b)[-1] == "staff_key"


def test_item8_constrained_reply_runs_classifier_and_guard_b_on_option_text(
    conn,
    su,  # noqa: ANN001
    world,
) -> None:  # noqa: ANN001
    class Spy(FakeClassifier):
        seen: list[str] = []

        def classify(self, text, history=()):  # noqa: ANN001, ANN201
            self.seen.append(str(getattr(text, "raw", text)))
            return super().classify(text, history)

    models = fake_models(
        classifier=Spy(), intent=FakeIntent("book_appointment", {"specialty": world.specialty})
    )
    b = _brain(conn, models)
    b.consent(True, "key", "en")
    b.verified = b.conv.patient_id = world.patients[0][0]  # as after identity
    assert _keys(b.final("I want to book an appointment").utterances)[0] == "voice.slot_choice_1"
    n_guard, n_clf = models.inbound.calls, models.classifier.calls
    turn = b.final("1")  # keypad 1 = option 1
    assert _keys(turn.utterances) == ["voice.booking_confirm"]  # still the approved reply
    assert models.inbound.calls == n_guard + 1 and models.classifier.calls == n_clf + 1
    row = su.execute(
        "SELECT details FROM audit_log WHERE action = 'chat.constrained_reply' AND "
        "entity_id = %s ORDER BY seq DESC LIMIT 1",
        (str(b.conv.id),),
    ).fetchone()[0]
    assert row["guard_b"] == "safe"


def test_item8_guard_b_unsafe_on_a_constrained_reply_stops_it(conn, world) -> None:
    from tests.chat.fixtures import FakeInbound

    models = fake_models(intent=FakeIntent("book_appointment", {"specialty": world.specialty}))
    b = _brain(conn, models)
    b.consent(True, "key", "en")
    b.final("I want to book an appointment")
    models.inbound.label = "unsafe"
    turn = b.final("1")
    assert "voice.identity_ask_id" not in _keys(turn.utterances)
    assert isinstance(models.inbound, FakeInbound)


def test_item8_classifier_uncertainty_on_a_constrained_reply_escalates(conn, world) -> None:
    from services.safety.classifier import ClassifierStatus

    models = fake_models(intent=FakeIntent("book_appointment", {"specialty": world.specialty}))
    b = _brain(conn, models)
    b.consent(True, "key", "en")
    b.final("I want to book an appointment")
    models.classifier.status = ClassifierStatus.TIMEOUT
    turn = b.final("1")
    # uncertainty escalates exactly as on a free-text turn (H01-C3): the "AI check unavailable"
    # hand-off with the emergency numbers is spoken first, never a silent pass
    assert _keys(turn.utterances)[0] == "safety.ai_unavailable_handoff"


def test_item8_identifiers_never_reach_a_model() -> None:
    from services.voice.brain import option_text

    assert option_text(("otp", None)) is None
    assert (
        option_text(("slot", {"id": "x"})) == "Yes, please book the appointment time you offered."
    )
    assert option_text(("intake", ("severity", "severe"))) == "It is severe."
    assert option_text(("drug_readback", "no")).startswith("No")


def test_item8_monitor_raises_and_alerts_without_a_reply(conn, su) -> None:
    from tests.chat.fixtures import FakeInbound

    models = fake_models(classifier=FakeClassifier(Route.EMERGENCY, "chest_pain"),
                         inbound=FakeInbound("unsafe"))  # fmt: skip
    b = _brain(conn, models)
    b.consent(True, "key", "en")
    turn = b.monitor("it hurts a lot", "en")
    assert turn.raised_emergency and _keys(turn.utterances)[0] == "safety.emergency_advice"
    assert "safety.inbound_refusal" not in _keys(turn.utterances)  # no refusal: monitoring only
    assert su.execute("SELECT count(*) FROM audit_log WHERE action = 'voice.monitor' AND "
                      "entity_id = %s", (str(b.conv.id),)).fetchone()[0] == 1  # fmt: skip
