"""ADR 0041 §4 on calls (real brain and database, fake 30B): general once, then specific, then the
keypad options; "Did you say Friday?"; one staff request and one callback entry per call."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import time
from types import SimpleNamespace

import pytest

from services.chat import nlu
from services.chat.engine import create_conversation
from services.models.client import ModelUnavailable, TransportError
from services.voice.brain import VoiceBrain, heard_value
from services.voice.orchestrator import CallOrchestrator, State
from tests.chat.test_adr0040_nlu import FakeLLM
from tests.voice.test_adr0040_call import _call
from tests.voice.test_call_flows import FakeClient, FakeSpeaker, SlowBrain
from tests.voice.test_k2_keypad_choices import _keys, conn  # noqa: F401
from tests.voice.test_u_owner_call_findings import _booked

LANGS = pytest.mark.parametrize("lang", ["en", "ur"])
MON = dt.date(2031, 1, 6)


def _alerts(su, b) -> list[tuple]:  # noqa: ANN001
    ref = hashlib.sha256(b.conv.ref.encode()).hexdigest()
    return su.execute("SELECT kind, severity, reason_codes FROM staff_alerts WHERE "
                      "session_ref_sha256 = %s ORDER BY created_at", (ref,)).fetchall()  # fmt: skip


@pytest.mark.parametrize(("text", "want"), [
    ("friday maybe", ("voice.heard_day_friday", "date", "2031-01-10")),
    ("جمعہ کو", ("voice.heard_day_friday", "date", "2031-01-10")),
    ("kal", ("voice.heard_day_tomorrow", "date", "2031-01-07")),
    ("aaj", ("voice.heard_day_today", "date", "2031-01-06")),
    ("something skin", ("voice.heard_spec_dermatology", "specialty", "dermatology")),
    ("skin or heart", None), ("friday or monday", None), ("the 28th", None), ("hello", None),
])  # fmt: skip
def test_what_was_probably_said(text, want) -> None:  # noqa: ANN001
    assert heard_value(text, MON) == want


@LANGS
@pytest.mark.parametrize("clear", [True, False])
def test_general_once_then_specific_then_keypad_never_twice(conn, lang, clear) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="other"), lang)
    say = (lambda t: _keys(b.final(t))) if clear else (lambda t: _keys(b.misheard(t, lang)))
    first = "voice.not_understood" if clear else "voice.repeat"
    assert say("blah blah blah") == [first]
    assert say("blah blah blah") == ["voice.reask_task"]
    assert say("blah blah blah") == ["voice.keypad_menu"]
    b.models.intent.client.will(intent="faq_hours")
    b.final("when are you open")  # understood: the count starts again
    b.models.intent.client.will(intent="other")
    assert say("blah blah blah") == [first]


@LANGS
def test_did_you_say_friday_yes_searches_that_day(conn, world, lang) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="other"), lang)
    b.verified = b.conv.patient_id = world.patients[0][0]
    said = "froiday friday" if lang == "en" else "جمعہ وغیرہ"
    assert _keys(b.misheard(said, lang)) == ["voice.heard_day_friday"]
    turn = b.final("yes" if lang == "en" else "جی ہاں")
    q = b._current_offer()
    assert turn.action in ("slots_offered", "no_slots")
    if q is not None:
        assert dt.date.fromisoformat(q[1]["query"]["date"]).weekday() == 4


@LANGS
def test_did_you_say_no_is_not_asked_again(conn, lang) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="other"), lang)
    assert _keys(b.misheard("skin skin", lang)) == ["voice.heard_spec_dermatology"]
    assert _keys(b.final("no" if lang == "en" else "نو")) == ["voice.reask_task"]
    assert "voice.heard_spec_dermatology" not in _keys(b.misheard("skin skin", lang))


def test_only_the_model_hearing_yes_does_not_confirm_the_guess(conn) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="confirm"), "en")
    b.misheard("skin skin", "en")
    t = b.final("I suppose that could be so")
    assert t.action == "nlu_reask_yes_no" and b._current_offer()[0] == "clarify_heard"


@LANGS
def test_choices_stay_open_and_come_back_the_third_time(conn, su, world, lang) -> None:  # noqa: ANN001, F811
    b = _call(conn, FakeLLM(intent="book_appointment", specialty="none"), lang)
    b.verified = b.conv.patient_id = world.patients[0][0]
    assert b.final("book an appointment").action == "slots_offered"
    offer = b._current_offer()
    assert _keys(b.misheard("blah blah", lang)) == ["voice.reask_number"]
    assert _keys(b.misheard("blah blah", lang)) == ["voice.reask_number"]
    assert "voice.slot_choice_1" in _keys(b.misheard("blah blah", lang))
    assert b._current_offer()[1]["slots"] == offer[1]["slots"]
    # the read-back: a doubtful "yes" is asked again, never taken
    assert _keys(b.final("1")) == ["voice.booking_confirm"]
    assert b.expects("yes") and not b.expects_choice("yes")
    assert _keys(b.misheard("yes", lang)) == ["voice.reask_yes_no"]
    assert _booked(su, world.patients[0][0]) == 0


@LANGS
def test_one_staff_request_and_one_callback_entry_per_call(conn, su, lang) -> None:  # noqa: ANN001, F811
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, None)  # AI unavailable: the same
    b.consent(True, "key", lang)
    for _ in range(4):
        assert _keys(b.request_staff("no_response", lang)) == ["voice.transfer"]
    assert _keys(b.keypad_menu(lang, "staff_unavailable")) == ["voice.keypad_menu"]
    assert _keys(b.silent_goodbye(lang)) == ["voice.silent_goodbye"]
    b.staff_missed("voice.hung_up_waiting")
    assert [a[0] for a in _alerts(su, b)] == ["voice_staff_requested", "voice_staff_unavailable"]


def test_an_emergency_still_raises_its_own_staff_request(conn, su) -> None:  # noqa: ANN001, F811
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, None)
    b.request_staff("key", "en")
    b.staff_missed("voice.staff_unavailable")
    b.partial("I have crushing chest pain and I cannot breathe", "en")
    b.request_staff("key", "en")
    b.staff_missed("voice.hung_up_waiting")
    got = [(a[0], a[1]) for a in _alerts(su, b)]
    assert ("voice_staff_requested", "emergency") in got
    assert ("voice_staff_unavailable", "emergency") in got


@LANGS
def test_opening_is_two_parts_and_the_long_one_until_approved(conn, lang, monkeypatch) -> None:  # noqa: ANN001, F811
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, None)
    assert [(u.template_key, u.language) for u in b.disclosure() + b.consent_question()] == [
        ("voice.disclosure_intro", "en"), ("voice.disclosure_intro", "ur"),
        ("voice.consent_question", "en"), ("voice.consent_question", "ur")]  # fmt: skip
    monkeypatch.setattr(VoiceBrain, "_templates_ready", lambda self, keys: False)
    assert _keys(b.disclosure()) == ["voice.disclosure"] * 2 and b.consent_question() == []


# -- owner decision 2026-12-29 (ADR 0041 §7): 4 s for the understanding call, never dead air ------
def test_understanding_call_has_4_s_per_attempt_and_no_other_call_does() -> None:
    from services.models.client import InMemoryRecorder
    from services.models.limiter import LimiterConfig, RequestLimiter
    from services.models.shared import CHAT, SharedModelClient

    seen: list[float] = []

    class Monitor:
        def status(self, _name):  # noqa: ANN001, ANN202
            return SimpleNamespace(state="available", reason="ok", endpoint="e",
                                   observed_served_id="s", observed_version="")  # fmt: skip

    class Transport:
        def post_json(self, _url, _body, timeout_s):  # noqa: ANN001, ANN202
            seen.append(timeout_s)
            raise TransportError("ReadTimeout", retryable=False)

    c = SharedModelClient(CHAT, Monitor(), InMemoryRecorder(), transport=Transport(),
                          limiter=RequestLimiter(LimiterConfig()))  # fmt: skip
    assert nlu.NluClassifier(c, channel="voice").classify("book Friday").status != "ok"
    for prio in ("safety", "other"):
        with pytest.raises(ModelUnavailable):
            c.chat([], prompt_version="p", max_tokens=1, priority=prio, channel="voice")
    assert seen == [4.0, 2.0, 2.0] and c.client.deadline_s == 5.0


@pytest.mark.parametrize("language", ["en", "ur"])
def test_slow_understanding_is_covered_by_one_moment_at_1_5_s(language: str) -> None:
    """The production waiting times: a 2.6 s reply -> "one moment please" at ~1.5 s, then the
    reply; the call does not go to staff."""

    async def main() -> None:
        brain, rules = SlowBrain(2.6), SlowBrain(0)
        speaker = FakeSpeaker(chunks=2, chunk_s=0.01)
        o = CallOrchestrator(brain, speaker, FakeClient(), rules_brain=rules, staff_poll_s=None)
        assert o.hold_s == 1.5 and o.give_up_s > 5.0  # past the model's 5 s deadline
        await o.start()
        o._disclosure_heard = True
        try:
            await o.on_key("1" if language == "en" else "2")
            assert o.language == language
            await o.feed({"type": "final", "text": "when are you open"})
            t0 = time.perf_counter()
            while "voice.one_moment" not in speaker.started and time.perf_counter() - t0 < 2.5:
                await asyncio.sleep(0.01)
            assert 1.3 < time.perf_counter() - t0 < 2.0
            await asyncio.sleep(1.6)
            assert speaker.started.index("voice.one_moment") < speaker.started.index("faq.hours")
            assert ("turn_timeout",) not in rules.calls and o.state is State.ACTIVE
        finally:
            await o.end()

    asyncio.run(main())
