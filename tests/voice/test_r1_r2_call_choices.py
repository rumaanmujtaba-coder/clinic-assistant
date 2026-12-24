"""R-1 / R-2 regression (owner call test 2026-12-23, ADR 0036): booking, changing and cancelling
by call, walked at state-machine level, by VOICE and by KEY, in ENGLISH and URDU.

What broke (calls 7f050930…, 954a0cce…): after "Sorry, I did not catch that" the pending
question was lost (the offer hung on the LAST assistant message), so a key went to the menu
("1" = book again, "2" = read the appointment again); "one", "the first one", "اوپشن ون",
"چینج" were not accepted as answers; and short answers were discarded as noise (short_fragment).

Every walk below inserts a "did not catch that" before EVERY answer. Synthetic data; fake models.
"""

from __future__ import annotations

import asyncio

import psycopg
import pytest

from services.chat.engine import create_conversation
from services.voice import brain as vb
from services.voice import choices
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeIntent, fake_models
from tests.frontdesk.fixtures import otp_for

CHOICES = [
    "voice.slot_choice_1",
    "voice.slot_choice_2",
    "voice.slot_choice_3",
    "voice.slots_choose",
]

# (language, mode) -> the answers a caller gives at each step
ANSWERS = {
    ("en", "voice"): {
        "choice": ["one", "the first one.", "option one", "اوپشن ون", "first one"],
        "yes": ["yes", "یس"],
        "change": ["change", "چینج"],
        "cancel": ["cancel", "کیمسل"],
    },
    ("ur", "voice"): {
        "choice": ["pehla", "ایک", "پہلا والا", "اپشن وان", "ون"],
        "yes": ["ji haan", "جی ہاں"],
        "change": ["تبدیل کریں", "چینج کر دیں"],
        "cancel": ["کینسل کر دیں", "منسوخ"],
    },
    ("en", "key"): {"choice": ["1"], "yes": ["1"], "change": ["1"], "cancel": ["2"]},
    ("ur", "key"): {"choice": ["۱", "1"], "yes": ["1"], "change": ["1"], "cancel": ["2"]},
}
CASES = list(ANSWERS)


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(
        **settings.conn_kwargs("app", test_db), autocommit=True, options="-c search_path=clinic"
    ) as c:
        yield c


def _keys(turn) -> list[str]:  # noqa: ANN001
    return [u.template_key for u in turn.utterances]


def _say(b: VoiceBrain, text: str, lang: str, mode: str):  # noqa: ANN202
    """The caller answers after a "did not catch that" (the R-1 / R-2 sequence)."""
    assert [u.template_key for u in b.repeat(lang)] == ["voice.repeat"]
    return b.final(text)  # a key in an active call is a constrained reply (orchestrator ACTIVE)


def _verified_brain(conn, su, world, i: int, lang: str):  # noqa: ANN001, ANN202
    conv, _ = create_conversation(conn, lang, channel="voice")
    intent = FakeIntent("book_appointment", {"specialty": world.specialty})
    b = VoiceBrain(conn, conv, fake_models(intent=intent))
    b.consent(True, "key", lang)
    turn = b.final("I want to book an appointment")
    assert _keys(turn) == ["voice.identity_ask_id"]
    _pid, _mrn, phone, dob = world.patients[i]
    assert b.identity_check(phone.lstrip("+"), dob, lang)[0] == "challenge_issued"
    status, utts = b.identity_code(otp_for(su, phone), turn.pending, lang)
    assert status == "verified" and [u.template_key for u in utts][1:] == CHOICES
    return b


@pytest.mark.parametrize(("lang", "mode"), CASES)
def test_book_by_call_every_answer_after_a_repeat(conn, su, world, lang, mode) -> None:  # noqa: ANN001
    a = ANSWERS[(lang, mode)]
    for i, choice in enumerate(a["choice"][:3]):
        b = _verified_brain(conn, su, world, i, lang)
        t = _say(b, choice, lang, mode)
        assert _keys(t) == ["voice.booking_confirm"], (choice, _keys(t))
        t = _say(b, a["yes"][i % len(a["yes"])], lang, mode)
        assert _keys(t) == ["booking.appointment_confirmed"] and t.action == "booked", choice
        assert (
            su.execute(
                "SELECT count(*) FROM appointments WHERE patient_id = %s AND status = 'booked'",
                (world.patients[i][0],),
            ).fetchone()[0]
            == 1
        )


@pytest.mark.parametrize(("lang", "mode"), CASES)
def test_change_and_cancel_by_call_every_answer_after_a_repeat(conn, su, world, lang, mode) -> None:  # noqa: ANN001, E501
    a = ANSWERS[(lang, mode)]
    b = _verified_brain(conn, su, world, 0, lang)
    assert _keys(_say(b, "1", lang, "key")) == ["voice.booking_confirm"]
    assert _keys(_say(b, "1", lang, "key")) == ["booking.appointment_confirmed"]
    # change: key 2 reads the appointment (no action said: "1 change, 2 cancel", ADR 0038 §6)
    # -> repeat -> "change" -> times -> repeat -> choice -> yes
    b.models.intent.intent = "cancel_appointment"
    assert _keys(b.final("2")) == ["voice.appointment_next"]
    t = _say(b, a["change"][-1], lang, mode)
    assert _keys(t) == CHOICES, _keys(t)
    assert _keys(_say(b, a["choice"][0], lang, mode)) == ["voice.booking_confirm"]
    t = _say(b, a["yes"][0], lang, mode)
    assert _keys(t) == ["booking.appointment_confirmed"] and t.action == "rescheduled"
    # cancel: read -> repeat -> "cancel" -> read-back -> repeat -> yes -> cancelled
    assert _keys(b.final("2")) == ["voice.appointment_next"]
    assert _keys(_say(b, a["cancel"][-1], lang, mode)) == ["voice.cancel_confirm"]
    assert _keys(_say(b, a["yes"][-1], lang, mode)) == ["voice.appointment_cancelled"]
    assert (
        su.execute(
            "SELECT count(*) FROM appointments WHERE patient_id = %s AND status = 'booked'",
            (world.patients[0][0],),
        ).fetchone()[0]
        == 0
    )


def test_keypad_mode_keys_survive_a_repeat_too(conn, su, world) -> None:
    """Keypad without the AI (no model): the key answers the pending question after a repeat
    (K-2, ADR 0039 §8: kind of doctor, then day, then time)."""
    from tests.voice.test_call_parity import _gp_doctor

    _gp_doctor(su)
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    b.consent(True, "key", "en")
    turn = b.key_noai("1", "en")
    _pid, _mrn, phone, dob = world.patients[1]
    b.identity_check(phone.lstrip("+"), dob, "en")
    status, utts = b.identity_code(otp_for(su, phone), turn.pending, "en")
    assert status == "verified" and [u.template_key for u in utts][1:] == ["voice.specialty_menu_1"]
    b.repeat("en")
    assert _keys(b.key_noai("1", "en"))[-1] == "voice.days_choose"
    b.repeat("en")
    assert _keys(b.key_noai("1", "en"))[-1] == "voice.slots_choose"
    b.repeat("en")
    assert _keys(b.key_noai("2", "en")) == ["voice.booking_confirm"]
    b.repeat("en")
    assert _keys(b.key_noai("1", "en")) == ["booking.appointment_confirmed"]


def test_free_text_is_never_taken_as_a_choice() -> None:
    for text in (
        "one of my children is ill",
        "I have pain in one leg",
        "no two",
        "do it now",
        "first I want to ask",
        "chest pain",
        "ون ٹو تھری فور فائیو سکس",
    ):
        assert choices.option_number(text, 3) is None, text
    assert choices.option_number("four", 3) is None  # not offered
    assert choices.appointment_action("I want to change my doctor") is None
    assert choices.appointment_action("cancel karein") == "cancel"


def test_expects_only_with_a_pending_question(conn, su, world) -> None:
    b = _verified_brain(conn, su, world, 2, "en")
    assert b.expects("one") and b.expects("اوپشن ون") and b.expects("the first one")
    assert not b.expects("hello there")
    b.repeat("en")
    assert b.expects("one")  # still pending after "did not catch that"
    conv, _ = create_conversation(conn, "en", channel="voice")
    fresh = VoiceBrain(conn, conv, fake_models())
    fresh.consent(True, "key", "en")
    assert not fresh.expects("one")  # nothing asked: a short fragment stays unclear


# -- orchestrator: an expected short answer is not noise; other noise checks stay -------------
class _Brain:
    def __init__(self, expected: bool) -> None:
        self.expected = expected
        self.calls: list = []

    def expects(self, text):  # noqa: ANN001, ANN201
        return self.expected


@pytest.mark.parametrize(
    ("expected", "ev", "unclear"),
    [
        (True, {"text": "one"}, False),
        (True, {"text": "چینج"}, False),
        (False, {"text": "ملکی ہے"}, True),  # noise fragment, nothing pending
        (True, {"text": "one", "avg_logprob": -1.8}, True),  # low confidence is never lifted
        (True, {"text": "one", "no_speech_prob": 0.9, "avg_logprob": -1.2}, True),
    ],
)
def test_short_fragment_lifted_only_for_an_expected_answer(expected, ev, unclear) -> None:  # noqa: ANN001
    from services.voice.orchestrator import CallOrchestrator

    o = CallOrchestrator(_Brain(expected), None, None)  # type: ignore[arg-type]
    seen: list[str] = []

    async def fake_unclear(text, reasons, advised):  # noqa: ANN001, ANN202
        seen.append("unclear")
        raise _Stop

    def fake_input() -> None:
        seen.append("clear")
        raise _Stop

    o._unclear = fake_unclear  # noqa: SLF001
    o._caller_input = fake_input  # noqa: SLF001

    async def run() -> None:
        try:
            await o._final(dict(ev))  # noqa: SLF001
        except _Stop:
            pass

    asyncio.run(run())
    assert seen == (["unclear"] if unclear else ["clear"]), seen


class _Stop(Exception):
    pass
