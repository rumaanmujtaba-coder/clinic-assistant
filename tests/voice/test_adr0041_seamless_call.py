"""ADR 0041 §2-§5 at state-machine level (fake brain, speaker, browser): the short opening and
consent, any key stops us, never over the caller, the silent call, the "heard" panel."""

from __future__ import annotations

import asyncio
import time

import pytest

from services.voice.orchestrator import CallOrchestrator, State, consent_answer
from tests.voice.test_orchestrator import FakeBrain, FakeClient, FakeSpeaker, U

GOOD = {"avg_logprob": -0.3, "no_speech_prob": 0.05, "duration_s": 0.9, "rms_dbfs": -28.0}


class Brain(FakeBrain):
    offer_accepts: tuple[str, ...] = ()

    def disclosure(self):  # noqa: ANN201
        self._log("disclosure")
        return [U("voice.disclosure_intro"), U("voice.disclosure_intro", "ur")]

    def consent_question(self):  # noqa: ANN201
        self._log("consent_question")
        return [U("voice.consent_question"), U("voice.consent_question", "ur")]

    def consent_reask(self):  # noqa: ANN201
        self._log("consent_reask")
        return [U("voice.consent_reask"), U("voice.consent_reask", "ur")]

    def keypad_menu(self, language, reason=None):  # noqa: ANN001, ANN201
        self._log("keypad_menu", reason)
        return [U("voice.keypad_menu", language)]

    def still_there(self, language):  # noqa: ANN001, ANN201
        self._log("still_there")
        return [U("voice.still_there", language)]

    def silent_goodbye(self, language):  # noqa: ANN001, ANN201
        self._log("silent_goodbye")
        return [U("voice.silent_goodbye", language)]

    def staff_hold(self, language):  # noqa: ANN001, ANN201
        self._log("staff_hold")
        return [U("voice.staff_hold", language)]

    def misheard(self, text, language):  # noqa: ANN001, ANN201
        self._log("missed", text)
        return [U("voice.repeat", language)]

    def expects_choice(self, text):  # noqa: ANN001, ANN201
        return text in self.offer_accepts

    expects = expects_choice


def _run(fn, chunks: int = 4, chunk_s: float = 0.02, **kw):  # noqa: ANN001, ANN003, ANN202
    async def main():  # noqa: ANN202
        b, sp, cl = Brain(), FakeSpeaker(chunks=chunks, chunk_s=chunk_s), FakeClient()
        o = CallOrchestrator(b, sp, cl, **{"consent_wait_s": 5, "tick_s": 0.02, **kw})
        await o.start()
        try:
            await fn(o, b, sp, cl)
        finally:
            await o.end()
        return b, sp, cl

    return asyncio.run(main())


async def _until(cond, timeout: float = 3.0) -> None:  # noqa: ANN001
    t0 = time.perf_counter()
    while not cond():
        assert time.perf_counter() - t0 < timeout, "timed out"
        await asyncio.sleep(0.005)


def _consents(b) -> list:  # noqa: ANN001
    return [c for c in b.calls if c[0] == "consent"]


# -- the opening ----------------------------------------------------------------------------------
def test_nothing_cuts_the_first_sentence() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: o.playing and sp.started)
        for k in ("1", "2", "5"):
            await o.on_key(k)
        await o.on_interrupt("space")
        assert o.playing and not _consents(b) and {"type": "stop"} not in cl.events

    _run(run)


@pytest.mark.parametrize(("key", "lang", "heard"), [("1", "en", 1), ("2", "ur", 2)])
def test_1_or_2_is_consent_as_soon_as_that_language_was_heard(key, lang, heard) -> None:  # noqa: ANN001
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: len(o._intro_heard) == heard)
        await o.on_key(key)
        assert o.state is State.ACTIVE and _consents(b) == [("consent", True, "key", lang)]

    _run(run)


def test_key_2_before_the_urdu_sentence_was_heard_is_not_consent() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: o._intro_heard == {"en"})
        await o.on_key("2")
        assert o.state is State.CONSENT and not _consents(b)

    _run(run)


@pytest.mark.parametrize("how", ["space", "keyboard", "7"])
@pytest.mark.parametrize(("said", "lang"), [("Yes.", "en"), ("جی ہاں۔", "ur"), ("یس", "en")])
def test_any_key_stops_the_question_then_a_clear_yes_counts(how, said, lang) -> None:  # noqa: ANN001
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: "voice.consent_question" in sp.started)
        await (o.on_key(how) if how == "7" else o.on_interrupt(how))
        assert not o.playing and {"type": "stop"} in cl.events
        assert o.state is State.CONSENT and not _consents(b)  # stopping is not consent
        await o.on_asr({"type": "speech_start"})
        await o.on_asr({"type": "final", "text": said, **GOOD})
        assert o.state is State.ACTIVE and _consents(b)[0][1:3] == (True, "speech")

    _run(run, chunks=20)


def test_speech_over_the_question_never_consents_and_is_not_answered() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: "voice.consent_question" in sp.started)
        await o.on_asr({"type": "speech_start"})
        await o.on_asr({"type": "final", "text": "yes", **GOOD})
        assert o.state is State.CONSENT and not _consents(b)
        assert not [c for c in b.calls if c[0] in ("consent_reask", "repeat")]

    _run(run, chunks=20)


@pytest.mark.parametrize("text", ["yes", "ji haan", "یس"])
def test_a_doubtful_yes_is_asked_again_and_the_reasons_are_recorded(text) -> None:  # noqa: ANN001
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: o._disclosure_heard and not o.playing)
        await o.on_asr({"type": "final", "text": text, **GOOD, "avg_logprob": -2.0})
        assert o.state is State.CONSENT and not _consents(b)
        ev = next(c for c in b.calls if c[:2] == ("event", "asr_suspect"))
        assert "low_confidence" in ev[2]["reasons"] and ev[2]["avg_logprob"] == -2.0
        assert text not in str(ev)  # never the words
        assert [c[0] for c in b.calls].count("consent_reask") == 1
        await _until(lambda: not o.playing)
        await o.on_asr({"type": "final", "text": text, **GOOD})
        assert o.state is State.ACTIVE

    _run(run)


@pytest.mark.parametrize(("text", "want"), [
    ("Yes, yes.", (True, "en")), ("yes yes yes", (True, "en")), ("Ji, haan.", (True, "ur")),
    ("Han ji", (True, "ur")), ("ہاں، ہاں", (True, "ur")), ("اوکے", (True, "ur")),
    ("نو", (False, "ur")), ("no no", (False, "en")), ("one", None), ("ایک", None),
    ("yes but my chest hurts", None), ("thank you", None), ("haan ji haan bilkul ok", None),
])  # fmt: skip
def test_closed_consent_answers(text, want) -> None:  # noqa: ANN001
    assert consent_answer(text) == want


def test_consent_does_not_time_out_while_the_caller_is_speaking() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: o._disclosure_heard and not o.playing)
        await o.on_asr({"type": "speech_start"})
        await asyncio.sleep(0.5)
        assert [c[0] for c in b.calls].count("consent_question") == 1  # still the first time
        await o.on_asr({"type": "final", "text": "ji haan", **GOOD})
        assert o.state is State.ACTIVE

    _run(run, consent_wait_s=0.2)


def test_asked_again_without_the_first_sentence_then_declined() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _until(lambda: o.state is State.DECLINED)
        names = [c[0] for c in b.calls]
        assert names.count("disclosure") == 1 and names.count("consent_question") == 2

    _run(run, consent_wait_s=0.15)


# -- keys while we speak --------------------------------------------------------------------------
@pytest.mark.parametrize("key", ["voice.menu", "safety.urgent_review_notice",
                                 "safety.ai_unavailable_handoff"])  # fmt: skip
def test_a_key_stops_everything_but_the_emergency_advice(key) -> None:  # noqa: ANN001
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        o.say([U(key)])
        await _until(lambda: o.current is not None)
        await o.on_interrupt("space")
        assert not o.playing
        o.say([U("safety.emergency_advice")])
        await _until(lambda: o.current is not None)
        await o.on_interrupt("space")
        await o.on_key("1")
        assert o.playing and o.pending_keys == ["1"]  # acted on after the advice

    _run(run, chunks=20)


async def _active(o) -> None:  # noqa: ANN001
    await _until(lambda: o._intro_heard >= {"en"})
    await o.on_key("1")
    await _until(lambda: not o.playing)


# -- never over the caller ------------------------------------------------------------------------
def test_words_that_go_on_after_our_audio_are_a_turn_and_we_wait_for_them() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        o.say([U("voice.menu")])
        await _until(lambda: o.current is not None)
        await o.on_asr({"type": "speech_start"})
        await _until(lambda: o.current is None)
        o.say([U("voice.anything_else")])
        await asyncio.sleep(0.2)
        assert "voice.anything_else" not in sp.started  # not while the caller speaks
        await asyncio.sleep(1.2)
        await o.on_asr({"type": "final", "text": "I want to book an appointment", **GOOD})
        assert ("final", "I want to book an appointment") in b.calls
        await _until(lambda: "voice.anything_else" in sp.started)

    _run(run)


@pytest.mark.parametrize("text", ["please say what you need", "yes"])
def test_echo_that_stops_with_our_audio_is_still_never_a_turn(text) -> None:  # noqa: ANN001
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        o.say([U("voice.menu")])
        await _until(lambda: o.current is not None)
        await o.on_asr({"type": "speech_start"})
        await _until(lambda: o.current is None)
        await asyncio.sleep(0.3)  # the end-of-turn silence: nothing was said after our audio
        await o.on_asr({"type": "final", "text": text, **GOOD})
        assert ("final", text) not in b.calls

    _run(run)


def test_an_expected_answer_is_accepted_at_lower_confidence_others_are_not() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        b.offer_accepts = ("پہلا",)
        await o.on_asr({"type": "final", "text": "پہلا", **GOOD, "avg_logprob": -1.3})
        assert ("final", "پہلا") in b.calls
        await o.on_asr({"type": "final", "text": "دوسرا والا وقت", **GOOD, "avg_logprob": -1.3})
        assert ("missed", "دوسرا والا وقت") in b.calls
        await o.on_asr({"type": "final", "text": "پہلا", **GOOD, "avg_logprob": -1.9})
        assert b.calls[-1] == ("missed", "پہلا")

    _run(run)


# -- the silent call ------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["active", "declined", "staff_unavailable"])
def test_a_silent_call_retries_once_says_goodbye_and_ends(path) -> None:  # noqa: ANN001
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        if path == "declined":
            await o._set_state(State.DECLINED)
        elif path == "staff_unavailable":
            await o.on_key("0")
        await asyncio.wait_for(o.ended.wait(), 4)
        names = [c[0] for c in b.calls]
        assert names.count("silent_goodbye") == 1 and names.count("still_there") == 1
        assert names.count("staff") == (1 if path == "staff_unavailable" else 0)
        assert sp.finished[-1] == "voice.silent_goodbye"  # heard to its end
        assert cl.events[-1] == {"type": "state", "state": "ended"}

    b, _, _ = _run(run, reprompt_s=0.15, staff_wait_s=0.3, staff_hold_every_s=5)
    assert ("event", "call_ended") in [c[:2] for c in b.calls]


def test_a_key_during_the_goodbye_keeps_the_call() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        await _until(lambda: "voice.silent_goodbye" in sp.started)
        await o.on_interrupt("space")
        await asyncio.sleep(0.1)
        assert not o.ended.is_set()

    _run(run, reprompt_s=0.3, chunks=8)


def test_a_silent_call_with_an_emergency_is_never_ended_by_us() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        b.emergency_on = "chest pain"
        await o.on_asr({"type": "partial", "text": "chest pain"})
        await asyncio.sleep(1.5)
        assert not o.ended.is_set() and ("silent_goodbye",) not in b.calls
        assert [c[0] for c in b.calls].count("keypad_menu") <= 2  # and no loop

    _run(run, reprompt_s=0.1, staff_wait_s=0.2, staff_hold_every_s=5)


# -- "Show what the assistant heard" --------------------------------------------------------------
def test_heard_panel_only_when_enabled_and_never_an_identity_answer() -> None:
    async def run(o, b, sp, cl):  # noqa: ANN001, ANN202
        await _active(o)
        await o.on_asr({"type": "final", "text": "I want to book", **GOOD})
        await o.on_asr({"type": "final", "text": "froiday maybe please", **GOOD,
                        "avg_logprob": -2.0})  # fmt: skip
        o.ident = {"step": "id", "id": None, "pending": None}
        await o.on_asr({"type": "final", "text": "zero three zero zero one two three", **GOOD})

    _, _, cl = _run(run, show_heard=True)
    heard = [e for e in cl.events if e["type"] == "heard"]
    assert heard[0] == {"type": "heard", "n": 1, "text": "I want to book", "unclear": []}
    assert heard[1]["n"] == 1 and heard[1]["understood"]["action"] == "x"
    assert heard[2]["unclear"] == ["low_confidence"]
    assert heard[3]["text"] == "[identity answer]" and "three" not in str(heard[3:])
    _, _, cl = _run(run)
    assert not [e for e in cl.events if e["type"].startswith("heard")]
