"""Identity by voice (Phase 7 part 2 item 6, ADR 0026) on Postgres: identifier + date of birth ->
one-time code by SMS to the REGISTERED phone -> verified -> the offered time is booked; wrong
details get the same spoken answer (no enumeration); identifiers and codes are never stored as
transcript; 3 failures lock. Synthetic patients only; no model is called."""

from __future__ import annotations

import datetime as dt

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.voice import brain as vb
from services.voice.brain import VoiceBrain, identifier
from tests.chat.fixtures import FakeIntent, fake_models
from tests.frontdesk.fixtures import otp_for


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _keys(utts) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in utts]


def _offered(conn, world):  # noqa: ANN001, ANN202
    models = fake_models(intent=FakeIntent("book_appointment"))
    models.intent.slots = {"specialty": world.specialty}
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, models)
    b.consent(True, "key", "en")
    assert _keys(b.final("I want to book").utterances) == ["voice.slot_offered"]
    turn = b.final("yes")
    assert turn.pending and turn.pending[0] == "book"
    return b, turn.pending


def test_identifier_digits() -> None:
    assert identifier("000101") == ("SYN-000101", None)
    assert identifier("101") == (None, None)
    assert identifier("03001234567") == (None, "+923001234567")
    assert identifier("923001234567") == (None, "+923001234567")


def test_verified_by_voice_then_booked(conn, su, world) -> None:
    b, pending = _offered(conn, world)
    pid, _mrn, phone, dob = world.patients[0]
    status, utts = b.identity_check(phone.lstrip("+"), dob, "en")
    assert status == "challenge_issued" and _keys(utts) == ["voice.identity_ask_code"]
    b.identity_heard("code")
    status, utts = b.identity_code(otp_for(su, phone), pending, "en")
    assert status == "verified"
    assert _keys(utts) == ["voice.identity_verified", "booking.appointment_confirmed"]
    appt = su.execute("SELECT booked_via, patient_id FROM appointments WHERE patient_id = %s",
                      (pid,)).fetchone()  # fmt: skip
    assert appt == ("voice", pid)
    assert su.execute("SELECT patient_id FROM chat_conversations WHERE id = %s",
                      (b.conv.id,)).fetchone()[0] == pid  # fmt: skip
    # identifiers, dates of birth and codes never enter the transcript
    rows = su.execute("SELECT body_text FROM chat_messages WHERE conversation_id = %s",
                      (b.conv.id,)).fetchall()  # fmt: skip
    bodies = " ".join(r[0] for r in rows)
    assert phone.lstrip("+") not in bodies and otp_for(su, phone) not in bodies
    assert "[identity answer: code; not stored]" in bodies


def test_wrong_details_same_answer_and_lock_after_three(conn, su, world) -> None:
    b, pending = _offered(conn, world)
    _pid, _mrn, phone, dob = world.patients[1]
    status, utts = b.identity_check(phone.lstrip("+"), dob + dt.timedelta(days=1), "en")
    assert status == "challenge_issued" and _keys(utts) == ["voice.identity_ask_code"]
    status, utts = b.identity_check(phone.lstrip("+"), dob, "en")
    assert status == "challenge_issued"
    assert _keys(b.identity_code("000000", pending, "en")[1]) == ["voice.identity_code_wrong"]
    b.identity_code("000001", pending, "en")
    status, utts = b.identity_code("000002", pending, "en")
    assert status == "locked" and "identity.locked" in _keys(utts)
    assert su.execute("SELECT count(*) FROM appointments a JOIN patients p ON p.id = a.patient_id "
                      "WHERE p.phone = %s", (phone,)).fetchone()[0] == 0  # fmt: skip


def test_verified_own_appointment_goes_to_staff_with_the_appointment(conn, su, world) -> None:
    b, pending = _offered(conn, world)
    _pid, _mrn, phone, dob = world.patients[2]
    b.identity_check(phone.lstrip("+"), dob, "en")
    b.identity_code(otp_for(su, phone), pending, "en")
    b.models.intent.intent = "cancel_appointment"
    turn = b.final("cancel my appointment")
    assert _keys(turn.utterances) == ["voice.appointment_handoff"]
    assert (
        su.execute(
            "SELECT count(*) FROM staff_alerts WHERE kind = 'voice_callback_request' "
            "AND 'voice.appointment_change' = ANY(reason_codes)"
        ).fetchone()[0]
        >= 1
    )
