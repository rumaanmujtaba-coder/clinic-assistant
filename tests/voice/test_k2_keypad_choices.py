"""K-2 (ADR 0039 §8): booking by keypad offers the kind of doctor, then the next days with free
times, as numbered choices (max 3 at a time, 9 for more), then the times. Every value read out is
system data (a free slot's date); no model is called. Synthetic data only."""

from __future__ import annotations

import datetime as dt
import os

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.voice import brain as vb
from services.voice.brain import KEYPAD_CHOICE_KEYS, SPEC_MENU_PAGES, VoiceBrain
from tests.chat.fixtures import fake_models
from tests.frontdesk.fixtures import otp_for
from tests.voice.test_call_parity import _Never

TZ = dt.timezone(dt.timedelta(hours=5))
SPEC = "gynaecology"  # page 2, option 1 (no other test uses it)


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _keys(t) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in getattr(t, "utterances", t)]


@pytest.fixture(scope="module")
def five_days(settings, test_db, chat_templates) -> list[dt.date]:  # noqa: ANN001
    """A gynaecology doctor with one free time on each of five days (+1, +2, +4, +5, +7)."""
    with psycopg.connect(**settings.conn_kwargs("superuser", test_db), autocommit=True,
                         options="-c search_path=clinic") as su:  # fmt: skip
        pid = su.execute(
            "INSERT INTO providers (display_name, specialty) VALUES (%s, %s) RETURNING id",
            (f"Dr Gyn {''.join(chr(97 + int(c)) for c in str(os.getpid()))}", SPEC),
        ).fetchone()[0]
        days = [dt.date.today() + dt.timedelta(days=n) for n in (1, 2, 4, 5, 7)]
        for d in days:
            start = dt.datetime.combine(d, dt.time(10, 0), TZ)
            su.execute("INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s)",
                       (pid, start, start + dt.timedelta(minutes=20)))  # fmt: skip
    return days


def _verified(conn, su, world, i: int, language: str = "en") -> VoiceBrain:  # noqa: ANN001
    never = _Never()
    conv, _ = create_conversation(conn, language, channel="voice")
    b = VoiceBrain(conn, conv, fake_models(classifier=never, inbound=never, intent=never))
    b.consent(True, "key", language)
    turn = b.key_noai("1", language)
    assert _keys(turn) == ["voice.identity_ask_id"] and turn.pending == ("spec_menu", {"page": 0})
    _pid, _mrn, phone, dob = world.patients[i]
    b.identity_check(phone.lstrip("+"), dob, language)
    status, utts = b.identity_code(otp_for(su, phone), turn.pending, language)
    assert status == "verified" and _keys(utts)[1:] == ["voice.specialty_menu_1"]
    return b


def _page_2(b: VoiceBrain, language: str):  # noqa: ANN202
    """9 = the next choices: ENT / eyes / bones (ADR 0041 §1), 9 again = the K-2 second page."""
    assert _keys(b.key_noai("9", language)) == ["voice.specialty_menu_3"]
    return b.key_noai("9", language)


def test_three_days_at_a_time_nine_for_more_and_back(conn, su, world, five_days) -> None:  # noqa: ANN001
    b = _verified(conn, su, world, 0)
    assert _keys(_page_2(b, "en")) == ["voice.specialty_menu_2"]
    t = b.key_noai("1", "en")  # page 2, key 1 = women's health (gynaecology)
    assert _keys(t) == ["voice.day_choice_1", "voice.day_choice_2", "voice.day_choice_3",
                        "voice.days_choose"]  # fmt: skip
    texts = [u.text for u in t.utterances]
    for d, line in zip(five_days[:3], texts, strict=False):
        assert d.strftime("%A") in line and str(d.day) in line  # the date of a free slot
    assert "press 1" in texts[0] and "press 3" in texts[2]
    t = b.key_noai("9", "en")  # later days: the last two
    assert _keys(t) == ["voice.day_choice_1", "voice.day_choice_2", "voice.days_choose"]
    assert five_days[3].strftime("%A") in t.utterances[0].text
    t = b.key_noai("9", "en")  # past the end: back to the first days
    assert five_days[0].strftime("%A") in t.utterances[0].text
    t = b.key_noai("2", "en")  # the second day: its free time, with the doctor
    assert _keys(t) == ["voice.slot_choice_1", "voice.slots_choose"]
    assert "Dr Gyn" in t.utterances[0].text
    assert _keys(b.key_noai("1", "en")) == ["voice.booking_confirm"]  # read back, never booked yet
    assert _keys(b.key_noai("1", "en")) == ["booking.appointment_confirmed"]
    booked = su.execute(
        "SELECT (s.starts_at AT TIME ZONE 'Asia/Karachi')::date FROM appointments a "
        "JOIN slots s ON s.id = a.slot_id WHERE a.patient_id = %s AND a.status = 'booked'",
        (world.patients[0][0],),
    ).fetchall()
    assert (five_days[1],) in booked


def test_urdu_menus_and_spoken_choice(conn, su, world, five_days) -> None:  # noqa: ANN001
    b = _verified(conn, su, world, 1, "ur")
    assert _keys(b.final("اگلا")) == ["voice.specialty_menu_3"]  # "next" spoken
    t = b.final("اگلا")
    assert _keys(t) == ["voice.specialty_menu_2"]
    t = b.final("پہلا")  # "the first one"
    assert _keys(t)[0] == "voice.day_choice_1" and t.utterances[0].language == "ur"
    assert "दबाएँ" in t.utterances[0].text  # the Urdu voice's TTS form


def test_a_key_that_fits_no_option_asks_again(conn, su, world, five_days) -> None:  # noqa: ANN001
    b = _verified(conn, su, world, 2)
    assert _keys(b.key_noai("7", "en"))[-1] == "voice.specialty_menu_1"  # the same page again
    _page_2(b, "en")
    b.key_noai("1", "en")
    assert _keys(b.key_noai("6", "en"))[-1] == "voice.days_choose"  # the days again


def test_no_free_day_goes_to_the_front_desk(conn, su, world) -> None:  # noqa: ANN001
    b = _verified(conn, su, world, 3)
    _page_2(b, "en")
    t = b.key_noai("3", "en")  # dermatology: nobody free in this test database
    assert _keys(t) == ["voice.no_slots"] and t.action == "no_slots"  # callback queue


def test_until_the_menus_are_approved_key_1_offers_times(conn, su, world, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(VoiceBrain, "_keypad_choices_ready", lambda self: False)
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    b.consent(True, "key", "en")
    assert b.key_noai("1", "en").pending == ("slots", {"query": {}})  # the earlier behaviour


def test_ready_needs_every_template(conn) -> None:  # noqa: ANN001
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    assert b._keypad_choices_ready() is True  # all approved in the test database
    assert set(KEYPAD_CHOICE_KEYS) == {
        "voice.specialty_menu_1", "voice.specialty_menu_2", "voice.specialty_menu_3",
        "voice.day_choice_1",
        "voice.day_choice_2", "voice.day_choice_3", "voice.days_choose",
    }  # fmt: skip
    assert all(len(specs) <= 3 for _, specs in SPEC_MENU_PAGES)


def test_day_menu_not_approved_offers_the_nearest_times(
    conn, su, world, five_days, monkeypatch
) -> None:  # noqa: ANN001, E501
    """Owner decision 2026-12-24: voice.days_choose was refused by guard B. Until it is approved,
    choosing the kind of doctor goes to the nearest free times (the earlier approved flow), never
    to silence and never to a day menu without its closing line."""
    from services.safety.pg import PgTemplateStore  # noqa: PLC0415
    from services.safety.templates.registry import TemplateError  # noqa: PLC0415

    real = PgTemplateStore.current

    def current(self, key):  # noqa: ANN001, ANN202
        if key == "voice.days_choose":
            raise TemplateError("not approved")
        return real(self, key)

    monkeypatch.setattr(PgTemplateStore, "current", current)
    b = _verified(conn, su, world, 0)  # the kind-of-doctor menu still works (approved)
    assert b._day_choices_ready() is False and b._keypad_choices_ready() is True
    _page_2(b, "en")
    t = b.key_noai("1", "en")  # women's health: straight to its free times
    keys = _keys(t)
    assert keys and keys[0] == "voice.slot_choice_1" and keys[-1] == "voice.slots_choose"
    assert not any(k.startswith("voice.day") for k in keys)
    assert "Dr Gyn" in t.utterances[0].text
    assert _keys(b.key_noai("1", "en")) == ["voice.booking_confirm"]  # read back, then confirm
