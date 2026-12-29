"""Voice call, Phase 7 part 2 items 6-8 and 10 (ADR 0026), orchestrator level with a fake brain:
keypad menu (ASR / AI down, caller's choice, declined consent), suspect transcripts never acted
on in any state, identity steps (spoken and typed; identifiers parsed closed-world, never acted
on unparsed), staff takeover (AI silent, transcript live, staff text spoken). No audio, GPU,
database or model."""

from __future__ import annotations

import asyncio
import datetime as dt

from services.voice.brain import Utterance, VoiceTurn
from services.voice.orchestrator import CallOrchestrator, State
from tests.voice.test_orchestrator import FakeBrain, FakeClient, FakeSpeaker, U, _idle


class Brain(FakeBrain):
    def __init__(self) -> None:
        super().__init__()
        self.mode = "ai"
        self.staff_rows: list[tuple[int, str, str | None]] = []
        self.pending = None
        self.code_ok = "482913"

    def consent(self, given, method, language, *, keypad=False):  # noqa: ANN001, ANN201
        self._log("consent", given, method, language)
        if not given:
            return [U("voice.consent_declined", language), U("voice.keypad_menu", language)]
        return [U("voice.keypad_menu" if keypad else "voice.menu", language)]

    def keypad_menu(self, language, reason=None):  # noqa: ANN001, ANN201
        self._log("keypad_menu", reason)
        return [U("voice.keypad_menu", language)]

    def keypad_choice(self, choice, language):  # noqa: ANN001, ANN201
        self._log("keypad_choice", choice)
        return [U("voice.keypad_callback", language)]

    def listen(self, text):  # noqa: ANN001, ANN201
        self._log("listen", text)
        return self.partial(text, "en")

    def final(self, text):  # noqa: ANN001, ANN201
        self._log("final", text)
        if self.pending:
            p, self.pending = self.pending, None
            return VoiceTurn([U("voice.identity_ask_id")], "routine", "identity_needed",
                             pending=p)  # fmt: skip
        return VoiceTurn([U(k) for k in self.final_reply], "routine", "x")

    def identity_heard(self, step):  # noqa: ANN001, ANN201
        self._log("heard", step)

    def identity_prompt(self, step, language):  # noqa: ANN001, ANN201
        self._log("prompt", step)
        return [U(f"voice.identity_ask_{step}")]

    def identity_check(self, digits, dob, language):  # noqa: ANN001, ANN201
        self._log("check", digits, dob)
        return "challenge_issued", [U("voice.identity_ask_code")]

    def identity_code(self, code, pending, language):  # noqa: ANN001, ANN201
        self._log("code", code, pending)
        if code == self.code_ok:
            return "verified", [U("voice.identity_verified"), U("booking.appointment_confirmed")]
        return "failed", [U("voice.identity_code_wrong")]

    def staff_poll(self, after_id):  # noqa: ANN001, ANN201
        rows = [r for r in self.staff_rows if r[0] > after_id]
        return self.mode, rows

    def staff_utterance(self, mid):  # noqa: ANN001, ANN201
        return Utterance(f"staff-{mid}", "staff.message", "en", "hello from staff")

    def last_message_id(self):  # noqa: ANN201
        return 0


def _call(coro_fn, *, keypad: bool = False):  # noqa: ANN001, ANN202
    async def main():  # noqa: ANN202
        brain, speaker, client = Brain(), FakeSpeaker(chunks=2, chunk_s=0.01), FakeClient()
        o = CallOrchestrator(brain, speaker, client, consent_wait_s=0.2, keypad=keypad,
                             staff_poll_s=0.02)  # fmt: skip
        await o.start()
        o._disclosure_heard = True  # V-1: the caller heard the question first
        try:
            await coro_fn(o, brain, speaker, client)
        finally:
            await o.end()

    asyncio.run(main())


# -- item 7: keypad menu ------------------------------------------------------------------------
def test_asr_or_ai_down_at_start_consent_by_key_then_keypad_menu() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _idle(o)
        assert o.state is State.KEYPAD and speaker.finished[-1] == "voice.keypad_menu"
        await o.on_key("1")
        await o.on_key("2")
        assert ("keypad_choice", "book") in brain.calls
        assert ("keypad_choice", "change") in brain.calls
        await o.on_key("7")  # anything else: the menu again
        assert brain.calls[-1] == ("keypad_menu", None)
        await o.on_key("0")
        assert o.state is State.TRANSFERRED

    _call(run, keypad=True)


def test_asr_down_mid_call_switches_to_keypad_menu() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        assert o.state is State.ACTIVE
        await o.keypad_mode("asr_down")
        assert o.state is State.KEYPAD
        assert ("keypad_menu", "asr_down") in brain.calls
        assert {"type": "keypad", "reason": "asr_down"} in client.events

    _call(run)


def test_caller_chooses_keypad_by_word() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_asr({"type": "final", "text": "keypad"})
        assert o.state is State.KEYPAD
        assert ("partial", "keypad") in brain.calls  # the rules still ran
        assert not any(c[0] == "final" for c in brain.calls)

    _call(run)


def test_declined_consent_offers_keypad_and_staff_without_asr() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "final", "text": "no"})
        await _idle(o)
        assert o.state is State.DECLINED and not o.listening_to_asr
        assert speaker.finished[-2:] == ["voice.consent_declined", "voice.keypad_menu"]
        n = len(brain.calls)
        await o.on_asr({"type": "final", "text": "book an appointment"})
        assert len(brain.calls) == n  # nothing heard is used after a decline
        await o.on_key("1")
        assert ("keypad_choice", "book") in brain.calls
        await o.on_key("0")
        assert ("staff", "key") in brain.calls

    _call(run)


# -- item 10: suspect transcripts ---------------------------------------------------------------
def test_suspect_is_never_consent_staff_keypad_or_identity() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        for text in ("yes", "staff", "keypad"):
            while o.playing:  # ADR 0041: never asked again over the question
                await asyncio.sleep(0.01)
            await o.on_asr({"type": "final", "text": text, "suspect": True})
        assert o.state is State.CONSENT
        assert [c for c in brain.calls if c[0] == "repeat"] == [("repeat",)] * 3
        await o.on_key("1")
        brain.pending = ("book", {"slot": {"slot_id": "x"}})
        await o.on_asr({"type": "final", "text": "book it"})
        assert o.ident is not None
        await o.on_asr({"type": "final", "text": "zero zero zero one zero one", "suspect": True})
        assert o.ident["step"] == "id"  # not acted on
        assert not any(c[0] == "heard" for c in brain.calls)

    _call(run)


# -- item 6: identity ---------------------------------------------------------------------------
def test_identity_spoken_end_to_end_then_resumes_the_booking() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.pending = ("book", {"slot": {"slot_id": "s1"}})
        await o.on_asr({"type": "final", "text": "yes"})
        assert o.ident == {
            "step": "id",
            "id": None,
            "pending": ("book", {"slot": {"slot_id": "s1"}}),
        }
        await o.on_asr({"type": "final", "text": "S Y N zero zero zero one zero one"})
        assert o.ident["step"] == "dob" and o.ident["id"] == "000101"
        await o.on_asr({"type": "final", "text": "fourteenth of March nineteen eighty five"})
        assert ("check", "000101", dt.date(1985, 3, 14)) in brain.calls
        await o.on_asr({"type": "final", "text": "four eight two nine one three"})
        assert o.ident is None
        assert ("code", "482913", ("book", {"slot": {"slot_id": "s1"}})) in brain.calls
        await _idle(o)
        assert "booking.appointment_confirmed" in speaker.finished
        # rules ran on every identity answer; only placeholders were recorded
        assert [c[1] for c in brain.calls if c[0] == "heard"] == ["id", "dob", "code"]

    _call(run)


def test_identity_typed_digits_and_wrong_code() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.pending = ("appointments", {})
        await o.on_asr({"type": "final", "text": "cancel my appointment"})
        await o.on_digits("03001234567")
        await o.on_digits("14031985")
        assert ("check", "03001234567", dt.date(1985, 3, 14)) in brain.calls
        await o.on_digits("111111")
        assert o.ident is not None and o.ident["step"] == "code"
        await o.on_digits("12ab")  # not digits: asked again
        assert brain.calls[-1] == ("prompt", "code")
        await o.on_digits("482913")
        assert o.ident is None

    _call(run)


def test_identity_unparsed_answer_leaves_the_flow_via_the_full_pipeline() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.pending = ("appointments", {})
        await o.on_asr({"type": "final", "text": "cancel my appointment"})
        await o.on_asr({"type": "final", "text": "I have chest pain"})
        assert o.ident is None
        assert ("final", "I have chest pain") in brain.calls  # rules ∪ classifier, not a parse

    _call(run)


def test_key_0_during_identity_is_staff() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.pending = ("appointments", {})
        await o.on_asr({"type": "final", "text": "cancel my appointment"})
        await o.on_key("0")
        assert o.ident is None and o.state is State.TRANSFERRED

    _call(run)


# -- item 8: staff takeover ---------------------------------------------------------------------
def test_staff_takeover_ai_silent_transcript_live_staff_text_spoken() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.mode = "human"
        await asyncio.sleep(0.1)
        assert o.state is State.STAFF
        await o.on_asr({"type": "final", "text": "can I come at five"})
        assert ("listen", "can I come at five") in brain.calls
        assert not any(c[0] == "final" for c in brain.calls)  # the AI says nothing
        brain.staff_rows.append((7, "staff", None))
        await asyncio.sleep(0.1)
        await _idle(o)
        assert "staff.message" in speaker.finished
        brain.mode = "ai"
        await asyncio.sleep(0.1)
        assert o.state is State.ACTIVE

    _call(run)


# -- no silence (owner decision 2026-12-08) -------------------------------------------------------
class SlowBrain(Brain):
    def __init__(self, delay: float) -> None:
        super().__init__()
        self.delay = delay

    def final(self, text):  # noqa: ANN001, ANN201
        import time as _t

        self._log("final", text)
        _t.sleep(self.delay)
        return VoiceTurn([U("faq.hours")], "routine", "x")

    def hold(self, language):  # noqa: ANN001, ANN201
        self._log("hold")
        return [U("voice.one_moment", language)]

    def turn_timeout(self, language):  # noqa: ANN001, ANN201
        self._log("turn_timeout")
        return [U("voice.transfer", language)]


def _slow_call(coro_fn, delay: float):  # noqa: ANN001, ANN202
    async def main():  # noqa: ANN202
        brain = SlowBrain(delay)
        rules = SlowBrain(0)  # the rules brain: own connection, never waits on the models
        speaker, client = FakeSpeaker(chunks=2, chunk_s=0.01), FakeClient()
        o = CallOrchestrator(brain, speaker, client, rules_brain=rules, consent_wait_s=5,
                             staff_poll_s=None, hold_s=0.15, give_up_s=0.6,
                             staff_wait_s=0.3)  # fmt: skip
        await o.start()
        o._disclosure_heard = True  # V-1: the caller heard the question first
        try:
            await coro_fn(o, brain, rules, speaker, client)
        finally:
            await o.end()

    asyncio.run(main())


def test_fast_reply_no_hold() -> None:
    async def run(o, brain, rules, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.feed({"type": "final", "text": "when are you open"})
        await asyncio.sleep(0.8)
        assert ("hold",) not in rules.calls and ("turn_timeout",) not in rules.calls
        assert "faq.hours" in speaker.started

    _slow_call(run, 0.0)


def test_slow_reply_gets_one_moment_then_the_reply() -> None:
    async def run(o, brain, rules, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.feed({"type": "final", "text": "when are you open"})
        await asyncio.sleep(0.8)
        assert ("hold",) in rules.calls and ("turn_timeout",) not in rules.calls
        await _idle(o)
        assert speaker.started.index("voice.one_moment") < speaker.started.index("faq.hours")
        assert o.state is State.ACTIVE

    _slow_call(run, 0.4)


def test_stuck_turn_goes_to_staff_then_keypad_never_silent() -> None:
    async def run(o, brain, rules, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.feed({"type": "final", "text": "when are you open"})
        await asyncio.sleep(0.8)
        assert ("hold",) in rules.calls and ("turn_timeout",) in rules.calls
        assert o.state is State.TRANSFERRED
        await asyncio.sleep(0.5)  # nobody took the call: keypad menu
        assert o.state is State.KEYPAD
        assert ("keypad_menu", "staff_unavailable") in rules.calls
        await asyncio.sleep(1.5)  # the late reply of the stuck turn is dropped, never spoken
        await _idle(o)
        assert "faq.hours" not in speaker.started
        assert speaker.started[-3:] == ["voice.one_moment", "voice.transfer", "voice.keypad_menu"]

    _slow_call(run, 2.0)


def test_staff_taking_the_call_stops_the_keypad_fallback() -> None:
    async def run(o, brain, rules, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.feed({"type": "final", "text": "when are you open"})
        await asyncio.sleep(0.75)
        o.state = State.STAFF  # staff took over (the watcher sets this)
        await asyncio.sleep(0.4)
        assert ("keypad_menu", "staff_unavailable") not in rules.calls

    _slow_call(run, 2.0)


# -- one-word consent answers (owner decision 2026-12-08): the consent prompt only -----------------
import pytest  # noqa: E402

from services.voice.orchestrator import consent_answer  # noqa: E402

ONE_WORD = [
    ("yes", (True, "en")), ("Yes.", (True, "en")), ("YES!", (True, "en")),
    ("no", (False, "en")), ("No.", (False, "en")), ("No,", (False, "en")),
    ("haan", (True, "ur")), ("Haan.", (True, "ur")), ("ji", (True, "ur")), ("Jee", (True, "ur")),
    ("nahi", (False, "ur")), ("Nahin.", (False, "ur")),
    ("ہاں", (True, "ur")), ("ہاں۔", (True, "ur")), ("جی", (True, "ur")), ("جی ہاں", (True, "ur")),
    ("نہیں", (False, "ur")), ("نہیں۔", (False, "ur")), ("جی نہیں", (False, "ur")),
]  # fmt: skip


@pytest.mark.parametrize(("text", "want"), ONE_WORD)
def test_one_word_consent_answers(text, want) -> None:  # noqa: ANN001
    assert consent_answer(text) == want

    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "final", "text": text})
        assert o.state is (State.ACTIVE if want[0] else State.DECLINED)
        assert o.language == want[1]

    _call(run)


def test_one_word_answers_are_consent_only_at_the_consent_prompt() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_asr({"type": "final", "text": "no"})  # now an ordinary turn, not a decline
        assert o.state is State.ACTIVE
        assert ("final", "no") in brain.calls
        assert [c for c in brain.calls if c[0] == "consent"] == [("consent", True, "key", "en")]

    _call(run)


def test_misheard_words_are_not_consent() -> None:
    # ASR heard TTS "No." as "Now," and "Haan" as "خان" (2026-12-08 probe): never guessed
    assert consent_answer("Now,") is None
    assert consent_answer("خان") is None
