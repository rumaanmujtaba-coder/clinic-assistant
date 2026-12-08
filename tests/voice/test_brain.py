"""The voice brain (ADR 0026) on Postgres with fake models: the chat engine on the voice channel,
call events, partial-transcript rules, spoken utterances only after the gate. No model is called.
"""

from __future__ import annotations

import psycopg
import pytest

from services.chat.engine import create_conversation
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
    assert _keys(utts) == ["voice.disclosure", "voice.disclosure"]
    assert [u.language for u in utts] == ["en", "ur"]
    assert all(u.version and u.content_sha256 and u.slots == {} for u in utts)
    assert "automated assistant" in utts[0].text and "ख़ुदकार" in utts[1].text  # TTS forms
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
    turn = b.final("I want to book an appointment")
    assert _keys(turn.utterances) == ["voice.slot_offered"]
    u = turn.utterances[0]
    assert set(u.slots) == {"appt_date", "appt_time"} and u.version and u.content_sha256
    assert u.slots["appt_time"] in u.text
    # "1" (key or speech) = the one offered time: a constrained reply -> identity first (item 6)
    calls = models.intent.calls
    turn = b.final("1")
    assert _keys(turn.utterances) == ["voice.identity_ask_id"] and models.intent.calls == calls
    assert turn.action == "identity_needed" and turn.pending[0] == "book"


def test_own_appointments_need_identity_first(conn) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("cancel_appointment")))
    turn = b.final("cancel my appointment")
    assert _keys(turn.utterances) == ["voice.identity_ask_id"]
    assert turn.pending == ("appointments", {})


def test_menu_when_not_understood(conn) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("other")))
    assert _keys(b.final("hmm").utterances) == ["voice.menu"]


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
