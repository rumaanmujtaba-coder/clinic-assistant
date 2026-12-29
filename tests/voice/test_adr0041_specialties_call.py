"""ADR 0041 §1 on calls: nearest days, "next" after them, no sticky filters, the third keypad
page."""

from __future__ import annotations

import datetime as dt

import pytest

from services.voice.brain import VoiceBrain
from tests.chat.test_adr0040_nlu import FakeLLM
from tests.voice.test_adr0040_call import _call
from tests.voice.test_k2_keypad_choices import _keys, _verified, conn  # noqa: F401

TZ = dt.timezone(dt.timedelta(hours=5))


@pytest.fixture
def eye(su):  # noqa: ANN001, ANN201
    """One eye doctor: two times on day +9 and one on each of +12 and +15 (none within a week)."""
    pid = su.execute("INSERT INTO providers (display_name, specialty) VALUES "
                     "('Dr Demo Parveen', 'ophthalmology') RETURNING id").fetchone()[0]  # fmt: skip
    days = [dt.date.today() + dt.timedelta(days=n) for n in (9, 9, 12, 15)]
    for i, d in enumerate(days):
        at = dt.datetime.combine(d, dt.time(10 + i, 0), TZ)
        su.execute("INSERT INTO slots (provider_id, starts_at, ends_at) VALUES (%s, %s, %s)",
                   (pid, at, at + dt.timedelta(minutes=20)))  # fmt: skip
    yield days
    su.execute("DELETE FROM slots WHERE provider_id = %s", (pid,))
    su.execute("UPDATE providers SET active = false WHERE id = %s", (pid,))


@pytest.mark.parametrize(
    ("lang", "said"), [("en", "an eye doctor tomorrow"), ("ur", "کل آنکھوں کے ڈاکٹر سے ملنا ہے")]
)
def test_nothing_that_day_offers_the_nearest_days(conn, world, eye, lang, said) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="book_appointment"), lang)
    b.verified = b.conv.patient_id = world.patients[0][0]
    t = b.final(said)
    assert _keys(t)[0] == "voice.no_slots_that_day" and t.action == "slots_offered"
    first = [s["starts_at"] for s in b._current_offer()[1]["slots"]]
    got = [dt.datetime.fromisoformat(s).astimezone(TZ).date() for s in first]
    assert got == [eye[0], eye[2], eye[3]]  # three different days, nearest first
    t = b.final("next")  # the fourth time, not "no free appointment"
    assert t.action == "slots_offered"
    assert b._current_offer()[1]["slots"][0]["starts_at"] not in first
    t = b.final("next")  # after the last one: the first ones again
    assert t.action == "slots_offered"


def test_a_failed_search_does_not_filter_the_next_one(conn, world, eye) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="book_appointment", specialty="psychiatry"), "en")
    b.verified = b.conv.patient_id = world.patients[1][0]
    assert b.final("a psychiatrist on Friday").action == "no_slots"
    b.models.intent.client.will(intent="book_appointment")
    assert b.final("book an appointment").action == "slots_offered"


def test_a_new_kind_of_doctor_replaces_the_doctor_named_before(conn, world, eye) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="book_appointment"), "en")
    b.verified = b.conv.patient_id = world.patients[1][0]
    b._memory["provider_id"] = "00000000-0000-0000-0000-000000000001"
    assert b.final("an eye doctor").action == "slots_offered"


def test_only_the_kind_of_doctor_said_is_a_booking(conn, world, eye) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="other"), "ur")
    b.verified = b.conv.patient_id = world.patients[1][0]
    assert b.final("aankh ka doctor").action == "slots_offered"


def test_eye_doctor_by_keypad_and_two_pages_until_approved(
        conn, su, world, eye, monkeypatch) -> None:  # noqa: ANN001, F811  # fmt: skip
    b = _verified(conn, su, world, 0)
    assert _keys(b.key_noai("9", "en")) == ["voice.specialty_menu_3"]
    assert "voice.day_choice_1" in _keys(b.key_noai("2", "en"))
    real = VoiceBrain._templates_ready
    monkeypatch.setattr(VoiceBrain, "_templates_ready", lambda self, keys: (
        "voice.specialty_menu_3" not in (ks := list(keys)) and real(self, ks)))  # fmt: skip
    b = _verified(conn, su, world, 1)
    assert _keys(b.key_noai("9", "en")) == ["voice.specialty_menu_2"]
    assert _keys(b.key_noai("9", "en")) == ["voice.specialty_menu_1"]
