"""E-z / T-17 and T-15 on calls (owner manual test 2026-12-23): the voice brain is the chat engine,
so a caller who has not verified gets the same intake questions on a nurse-review or urgent route,
and an urgent caller hears "to book a same-day appointment I first need to confirm your
identity", then the identity questions, then today's free times; after the booking the intake
questions follow. Synthetic data only; no model is called (fakes)."""

from __future__ import annotations

import datetime as dt

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.frontdesk.scheduling import CLINIC_TZ
from services.safety.redflag.engine import Route
from services.voice import brain as vb
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeClassifier, FakeIntent, fake_models
from tests.frontdesk.fixtures import otp_for


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _keys(utts) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in utts]


def _brain(conn, models, today=None) -> VoiceBrain:  # noqa: ANN001
    conv, _ = create_conversation(conn, "en", channel="voice")
    kw = {"today": (lambda: today)} if today else {}
    b = VoiceBrain(conn, conv, models, **kw)
    b.consent(True, "key", "en")
    return b


def _same_day_slot(su, world) -> tuple[object, dt.date]:  # noqa: ANN001
    """A free time 40 minutes from now; `today` is its clinic-local date (never flaky)."""
    start = dt.datetime.now(CLINIC_TZ) + dt.timedelta(minutes=40)
    pid = su.execute("SELECT provider_id FROM slots WHERE id = %s", (world.slots[0],)).fetchone()[0]
    sid = su.execute(
        "INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s) RETURNING id",
        (pid, start, start + dt.timedelta(minutes=20)),
    ).fetchone()[0]
    return sid, start.date()


def _intake_rows(su, cid) -> list[str]:  # noqa: ANN001
    return [r[0] for r in su.execute(
        "SELECT question FROM intake_answers WHERE conversation_id = %s ORDER BY id",
        (cid,)).fetchall()]  # fmt: skip


def test_nurse_review_call_unverified_intake_by_key_then_unverified_draft(conn, su) -> None:
    clf = FakeClassifier(Route.NURSE_REVIEW, "other_red_flag", symptoms=("cough",))
    b = _brain(conn, fake_models(classifier=clf, intent=FakeIntent("other")))
    turn = b.final("No chest pain, just a cough for three days")
    assert _keys(turn.utterances)[-1] == "intake.onset" and turn.action == "intake"
    clf.route = Route.ROUTINE
    b.final("4")
    b.final("1")
    turn = b.final("1")
    assert turn.action == "intake_complete" and _keys(turn.utterances)[-1] == "intake.complete"
    row = su.execute(
        "SELECT patient_id, state FROM triage_results WHERE intake_ref = %s", (b.conv.ref,)
    ).fetchone()
    assert row == (None, "draft")


def test_t15_urgent_caller_identity_first_then_same_day_then_intake(conn, su, world) -> None:
    sid, today = _same_day_slot(su, world)
    clf = FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer")
    b = _brain(conn, fake_models(classifier=clf, intent=FakeIntent("other")), today)
    turn = b.final("I found a lump in my breast")
    keys = _keys(turn.utterances)
    assert keys[-3:] == ["safety.urgent_review_notice", "voice.urgent_verify_for_same_day",
                         "voice.identity_ask_id"]  # fmt: skip
    assert turn.action == "identity_needed"
    assert turn.pending == ("slots", {"query": {"date": today.isoformat()}})
    assert _intake_rows(su, b.conv.id) == ["complaint"]  # waits behind the identity questions
    _pid, _mrn, phone, dob = world.patients[3]
    clf.route = Route.ROUTINE
    status, _ = b.identity_check(phone.lstrip("+"), dob, "en")
    assert status == "challenge_issued"
    status, utts = b.identity_code(otp_for(su, phone), turn.pending, "en")
    assert status == "verified"
    keys = _keys(utts)
    assert keys[0] == "voice.identity_verified" and keys[-1] == "voice.slots_choose"
    # the first time read out is today's (the earliest same-day time comes first)
    offer = su.execute(
        "SELECT payload FROM chat_offers WHERE conversation_id = %s ORDER BY id DESC LIMIT 1",
        (b.conv.id,),
    ).fetchone()[0]
    assert offer["query"] == {"date": today.isoformat()}
    assert dt.datetime.fromisoformat(offer["slots"][0]["starts_at"]).astimezone(
        CLINIC_TZ).date() == today  # fmt: skip
    first = offer["slots"][0]["slot_id"]
    assert _keys(b.final("1").utterances) == ["voice.booking_confirm"]
    utts = b.final("1").utterances
    assert _keys(utts) == ["booking.appointment_confirmed", "intake.onset"]
    assert su.execute("SELECT patient_id FROM appointments WHERE slot_id = %s",
                      (first,)).fetchone() == (world.patients[3][0],)  # fmt: skip
    assert sid  # the same-day slot exists for this test


def test_t15_call_falls_back_until_the_template_is_approved(conn, su, world, monkeypatch) -> None:
    _sid, today = _same_day_slot(su, world)
    monkeypatch.setattr(vb, "URGENT_VERIFY", "chat.not_approved_t15")
    clf = FakeClassifier(Route.URGENT_REVIEW, "suspected_cancer")
    b = _brain(conn, fake_models(classifier=clf, intent=FakeIntent("other")), today)
    turn = b.final("I found a lump in my breast")
    assert _keys(turn.utterances)[-1] == "voice.slot_offered"  # the earlier behaviour
    assert turn.action == "escalated_urgent"
    assert _intake_rows(su, b.conv.id) == ["complaint"]


def test_no_intake_on_an_emergency_call(conn, su) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("report_symptoms")))
    turn = b.final("I have crushing chest pain and I am sweating")
    assert "intake.onset" not in _keys(turn.utterances)
    assert _intake_rows(su, b.conv.id) == []
