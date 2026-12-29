"""Call / chat parity (owner 2026-12-22, ADR 0032) at the voice brain on Postgres: booking by call
(day, doctor, specialty; identity first; up to 3 free times; "next"; pick by voice or key; read
back before booking; nothing that day -> the nearest days; nothing at all -> callback list),
keypad booking WITHOUT any model, cancelling read back first, keypad-menu keys never reach the
intent model (V-2), language switch, intake answers by key, staff quick replies spoken on a call.
Synthetic data only; no model is called (fakes)."""

from __future__ import annotations

import datetime as dt
import itertools
import os
import uuid

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.voice import brain as vb
from services.voice.brain import QUICK_REPLY_KEYS, VoiceBrain, language_switch
from tests.chat.fixtures import FakeIntent, fake_models
from tests.frontdesk.fixtures import otp_for

_N = itertools.count()
CHOICES = ["voice.slot_choice_1", "voice.slot_choice_2", "voice.slot_choice_3",
           "voice.slots_choose"]  # fmt: skip


@pytest.fixture(scope="module")
def voice_quick_templates(settings, test_db, chat_templates) -> None:  # noqa: ANN001
    from services.safety.pg import seed_catalog
    from services.safety.templates.registry import TemplateError, load_catalog
    from services.staff_messages.quick_replies import QUICK_REPLY_KEYS as KEYS

    with psycopg.connect(**settings.conn_kwargs("superuser", test_db), autocommit=True,
                         options="-c search_path=clinic") as su:  # fmt: skip
        approver = su.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES "
            "(%s, '$argon2id$v=19$m=65536,t=3,p=4$x$y', 'clinician', 'QR voice') RETURNING id",
            (f"qrvoice-{os.getpid()}-{next(_N)}",),
        ).fetchone()[0]
        cat = load_catalog()
        for key in KEYS:
            try:
                seed_catalog(su, approver, {key: cat[key]}, deploy_profile="test")
            except TemplateError:
                pass  # already approved by another module's fixture


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _keys(utts) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in utts]


class _Never:
    """A model that must not be called (keypad without the AI, V-2 menu keys)."""

    calls = 0
    model_id = "never"

    def classify(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
        raise AssertionError("no model may be called here")

    check = classify


def _brain(conn, models=None, language="en") -> VoiceBrain:  # noqa: ANN001
    conv, _ = create_conversation(conn, language, channel="voice")
    b = VoiceBrain(conn, conv, models or fake_models())
    b.consent(True, "key", language)
    return b


def _second_doctor(su, world, name: str = "Dr Areeba Akhtar") -> tuple:  # noqa: ANN001
    """Another provider (same specialty) with two free times on day +4, 10:00 and 11:00."""
    pid = su.execute(
        "INSERT INTO providers (display_name, specialty) VALUES (%s, %s) RETURNING id",
        (name, world.specialty),
    ).fetchone()[0]
    day = dt.date.today() + dt.timedelta(days=4)
    tz = dt.timezone(dt.timedelta(hours=5))
    slots = []
    for h in (10, 11):
        start = dt.datetime.combine(day, dt.time(h, 0), tz)
        slots.append(su.execute(
            "INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s) RETURNING id",
            (pid, start, start + dt.timedelta(minutes=20))).fetchone()[0])  # fmt: skip
    return pid, day, slots


def _verify(b, su, world, i: int, pending):  # noqa: ANN001, ANN202
    _pid, _mrn, phone, dob = world.patients[i]
    status, _ = b.identity_check(phone.lstrip("+"), dob, "en")
    assert status == "challenge_issued"
    return b.identity_code(otp_for(su, phone), pending, "en")


# -- P2: booking by call -------------------------------------------------------------------------
def test_book_for_a_day_with_a_named_doctor_identity_first_then_read_back(conn, su, world) -> None:
    pid2, day, slots2 = _second_doctor(su, world)
    models = fake_models(intent=FakeIntent("book_appointment", {"date": day.isoformat()}))
    b = _brain(conn, models)
    turn = b.final("Book for Friday with Dr Areeba Akhtar")
    assert _keys(turn.utterances) == ["voice.identity_ask_id"]
    assert turn.pending == ("slots", {"query": {"date": day.isoformat(),
                                                "provider_id": str(pid2)}})  # fmt: skip
    status, utts = _verify(b, su, world, 0, turn.pending)
    assert status == "verified"
    # only that doctor's two times on that day, read out with the doctor's name
    assert _keys(utts) == ["voice.identity_verified", "voice.slot_choice_1",
                           "voice.slot_choice_2", "voice.slots_choose"]  # fmt: skip
    assert all("Dr Areeba Akhtar" in u.text for u in utts[1:3])
    # pick by voice ("doosra wala"), read back, "no" -> the list again, then key 1, key 1
    assert _keys(b.final("doosra wala").utterances) == ["voice.booking_confirm"]
    assert _keys(b.final("nahi").utterances) == CHOICES[:2] + CHOICES[3:]
    assert _keys(b.final("1").utterances) == ["voice.booking_confirm"]
    assert (
        su.execute(
            "SELECT count(*) FROM appointments WHERE patient_id = %s", (world.patients[0][0],)
        ).fetchone()[0]
        == 0
    )  # never booked before "yes"
    assert _keys(b.final("1").utterances) == ["booking.appointment_confirmed"]
    row = su.execute("SELECT slot_id, booked_via FROM appointments WHERE patient_id = %s",
                     (world.patients[0][0],)).fetchone()  # fmt: skip
    assert row == (slots2[0], "voice")


def test_surname_alone_and_ambiguous_names(conn, su, world) -> None:
    tag = f"zq{os.getpid()}x{next(_N)}"  # unique per run: the test DB keeps providers
    pid2, _day, _ = _second_doctor(su, world, f"Dr Areeba {tag}")
    b = _brain(conn)
    assert b._provider_in(f"with dr areeba {tag} please") == pid2
    assert b._provider_in(f"with doctor {tag}") == pid2  # surname alone, unique
    _second_doctor(su, world, f"Dr Sana {tag}")
    assert b._provider_in(f"with doctor {tag}") is None  # two match: never a guess


def test_next_reads_three_more_and_nothing_that_day_offers_the_nearest(conn, su, world) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("book_appointment",
                                                   {"specialty": world.specialty})))  # fmt: skip
    b.verified = b.conv.patient_id = world.patients[1][0]  # as after identity
    first = b.final("I want to book")
    assert _keys(first.utterances) == CHOICES
    offer1 = [s["slot_id"] for s in b._current_offer()[1]["slots"]]
    assert _keys(b.final("next").utterances) == CHOICES
    offer2 = [s["slot_id"] for s in b._current_offer()[1]["slots"]]
    assert offer1 == [str(s) for s in world.slots[:3]]
    assert offer2 == [str(s) for s in world.slots[3:6]]
    # a day with nothing free (day +2): "nothing that day", then the nearest times (day +3)
    empty = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    b.models.intent.slots = {"date": empty, "specialty": world.specialty}
    turn = b.final("book for that day")
    assert _keys(turn.utterances) == ["voice.no_slots_that_day", *CHOICES]


def test_nothing_bookable_goes_to_the_callback_list(conn, su, world) -> None:
    intent = FakeIntent("book_appointment", {"specialty": "no_such_specialty_x"})
    b = _brain(conn, fake_models(intent=intent))
    b.verified = b.conv.patient_id = world.patients[2][0]  # as after identity
    turn = b.final("book please")
    assert turn.action == "no_slots" and _keys(turn.utterances) == ["voice.no_slots"]
    from services.frontdesk.api import CALLBACK_KINDS, CALLBACK_REASONS

    assert "voice_booking_help" in CALLBACK_KINDS
    assert CALLBACK_REASONS["voice.no_slots"] == "no_slots"


def _gp_doctor(su) -> uuid.UUID:  # noqa: ANN001
    """A general-practice doctor (K-2 keypad menu, key 1) with three free times on day +2."""
    pid = su.execute(
        "INSERT INTO providers (display_name, specialty) VALUES (%s, 'general_practice') "
        "RETURNING id",
        # letters only: provider names in spoken slots are validated (slot.provider_invalid)
        (f"Dr Gp {''.join(chr(97 + int(c)) for c in f'{os.getpid()}{next(_N)}')}",),
    ).fetchone()[0]
    day = dt.date.today() + dt.timedelta(days=2)
    tz = dt.timezone(dt.timedelta(hours=5))
    for h in (9, 10, 11):
        start = dt.datetime.combine(day, dt.time(h, 0), tz)
        su.execute("INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s)",
                   (pid, start, start + dt.timedelta(minutes=20)))  # fmt: skip
    return pid


def test_keypad_booking_without_any_model(conn, su, world) -> None:
    """K-2 (ADR 0039 §8): key 1 -> identity -> kind of doctor -> day -> time -> read-back ->
    booked, all by keys, no model."""
    _gp_doctor(su)
    never = _Never()
    b = _brain(conn, fake_models(classifier=never, inbound=never, intent=never))
    turn = b.key_noai("1", "en")  # 1 = book
    assert _keys(turn.utterances) == ["voice.identity_ask_id"] and turn.pending[0] == "spec_menu"
    status, utts = _verify(b, su, world, 3, turn.pending)  # typed digits in the orchestrator
    assert status == "verified" and _keys(utts)[1:] == ["voice.specialty_menu_1"]
    assert _keys(b.key_noai("9", "en").utterances) == ["voice.specialty_menu_3"]  # 9 = more
    assert _keys(b.key_noai("9", "en").utterances) == ["voice.specialty_menu_2"]
    assert _keys(b.key_noai("9", "en").utterances) == ["voice.specialty_menu_1"]  # and back
    days = _keys(b.key_noai("1", "en").utterances)  # 1 = a general doctor
    assert days[0] == "voice.day_choice_1" and days[-1] == "voice.days_choose" and len(days) <= 4
    times = _keys(b.key_noai("1", "en").utterances)  # the first day
    assert times[0] == "voice.slot_choice_1" and times[-1] == "voice.slots_choose"
    assert _keys(b.key_noai("1", "en").utterances) == ["voice.booking_confirm"]
    assert _keys(b.key_noai("7", "en").utterances) == ["voice.booking_confirm"]  # re-asked
    assert _keys(b.key_noai("1", "en").utterances) == ["booking.appointment_confirmed"]
    assert su.execute("SELECT count(*) FROM appointments WHERE patient_id = %s",
                      (world.patients[3][0],)).fetchone()[0] == 1  # fmt: skip


# -- P3: appointments, menu keys (V-2), language, intake --------------------------------------
def test_cancel_is_read_back_first_and_no_keeps_it(conn, su, world) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("book_appointment",
                                                   {"specialty": world.specialty})))  # fmt: skip
    turn = b.final("book")
    _verify(b, su, world, 0, turn.pending)  # bound to the patient (PHI template next)
    b.final("1")
    b.final("yes")
    b.models.intent.intent = "cancel_appointment"
    # the only appointment + "cancel": straight to its read-back (owner 2026-12-24, ADR 0038 §6)
    assert _keys(b.final("I want to cancel").utterances) == ["voice.cancel_confirm"]
    assert _keys(b.final("2").utterances) == [
        "voice.anything_else"
    ]  # 2 = keep it; U-2: not the whole menu
    assert su.execute("SELECT status FROM appointments WHERE patient_id = %s",
                      (world.patients[0][0],)).fetchone()[0] == "booked"  # fmt: skip
    assert _keys(b.final("I want to cancel").utterances) == ["voice.cancel_confirm"]
    assert _keys(b.final("1").utterances) == ["voice.appointment_cancelled"]
    assert su.execute("SELECT status FROM appointments WHERE patient_id = %s",
                      (world.patients[0][0],)).fetchone()[0] == "cancelled"  # fmt: skip


@pytest.mark.parametrize("digit", list("123456789"))
def test_v2_no_key_ever_reaches_the_intent_model(conn, digit) -> None:  # noqa: ANN001
    models = fake_models(intent=FakeIntent("request_human"))
    b = _brain(conn, models)
    turn = b.final(digit)
    assert models.intent.calls == 0
    assert "voice.transfer" not in _keys(turn.utterances)  # only 0 / "staff" transfers
    expect = {"1": ["voice.identity_ask_id"], "2": ["voice.identity_ask_id"],
              "8": ["voice.menu"]}.get(digit, ["voice.keypad_menu"])  # fmt: skip
    assert _keys(turn.utterances) == expect


def test_key_8_and_spoken_switch_change_the_language(conn) -> None:
    b = _brain(conn)
    turn = b.final("8")
    assert turn.action == "language:ur" and turn.utterances[0].language == "ur"
    assert b.conv.language == "ur"
    assert language_switch("Urdu mein baat karein") == "ur"
    assert language_switch("انگریزی میں بات کریں") == "en"
    assert language_switch("English please.") == "en"
    assert language_switch("I want an Urdu speaking doctor") is None
    assert _keys(b.switch_language("en")) == ["voice.menu"] and b.conv.language == "en"


def test_intake_answers_by_key_are_not_menu_keys(conn) -> None:
    b = _brain(conn, fake_models(intent=FakeIntent("report_symptoms")))
    assert _keys(b.final("I have a cough").utterances) == ["intake.onset"]
    assert _keys(b.final("2").utterances) == ["intake.severity"]  # option 2, not "appointments"


# -- staff quick replies on a call (owner addition 2026-12-22) -----------------------------------
@pytest.mark.parametrize("language", ["en", "ur"])
def test_quick_reply_on_a_call_is_spoken_from_template_audio(api, factory, su, conn,
                                                             voice_quick_templates,
                                                             language) -> None:  # noqa: ANN001  # fmt: skip
    from services.staff_messages.quick_replies import QUICK_REPLY_KEYS as API_KEYS

    assert API_KEYS == QUICK_REPLY_KEYS
    conv, _ = create_conversation(conn, language, channel="voice")
    hs = {"Authorization": f"Bearer {factory.user('front_desk').token}"}

    class _NoGuard:
        model_id = "never"

        def verdict(self, text):  # noqa: ANN001, ANN202
            raise AssertionError("guard B must not be called for a quick reply")

    api.app.state.staff_guard_provider = lambda: _NoGuard()
    assert api.post(f"/frontdesk/conversations/{conv.id}/takeover", headers=hs).status_code == 200
    r = api.post(f"/frontdesk/conversations/{conv.id}/quick-replies", headers=hs,
                 json={"key": "staff.quick.please_hold"})  # fmt: skip
    assert r.status_code == 200 and r.json()["status"] == "sent", r.text
    b = VoiceBrain(conn, conv, fake_models())
    mode, rows = b.staff_poll(0)
    mid = next(m for m, role, key in rows if key == "staff.quick.please_hold")
    u = b.staff_utterance(mid)
    assert u is not None and u.template_key == "staff.quick.please_hold"
    assert u.version is not None and u.content_sha256  # approved template audio
    assert u.language == language
    audit = su.execute("SELECT details FROM audit_log WHERE action = 'staff.quick_reply' AND "
                       "entity_id = %s", (str(conv.id),)).fetchone()[0]  # fmt: skip
    assert audit["runtime_guard_b"] is False and audit["result"] == "pass"
