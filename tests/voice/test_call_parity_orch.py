"""Call / chat parity (owner 2026-12-22, ADR 0032) at the call state machine, with fake brains:
V-2 (every key 1-9 in every call state: the next prompt, never a transfer; keypad states book by
keys with no model), V-3 (noise fragments and hallucination phrases are "[unclear audio]", never
acted on), V-4 (while nobody has joined, clear speech is handled; the staff request stays and goes
on the callback list on hang-up; after an EMERGENCY the call keeps waiting for staff), language
switch (spoken and key 8). V-1 is in tests/safety/test_v1_explicit_consent.py. No audio, GPU,
database or model."""

from __future__ import annotations

import pytest

from services.voice.brain import VoiceTurn
from services.voice.orchestrator import CallOrchestrator, State
from tests.voice.test_call_fixes import Brain as FixBrain
from tests.voice.test_call_fixes import _call, _to_state, _until
from tests.voice.test_orchestrator import U


class Brain(FixBrain):
    def __init__(self) -> None:
        super().__init__()
        self.missed: list[str] = []

    def key_noai(self, digit, language):  # noqa: ANN001, ANN201
        self._log("key_noai", digit)
        if digit == "8":
            return VoiceTurn([U("voice.menu", "ur")], "routine", "language:ur")
        return VoiceTurn([U("voice.slot_choice_1"), U("voice.slots_choose")], "routine", "key")

    def switch_language(self, language):  # noqa: ANN001, ANN201
        self._log("switch_language", language)
        return [U("voice.menu", language)]

    def set_language(self, language):  # noqa: ANN001, ANN201
        self._log("set_language", language)

    def staff_missed(self, code):  # noqa: ANN001, ANN201
        self._log("staff_missed", code)
        self.missed.append(code)

    def final(self, text):  # noqa: ANN001, ANN201
        if text == "8":
            self._log("final", text)
            return VoiceTurn([U("voice.menu", "ur")], "routine", "language:ur")
        return super().final(text)


def _pcall(fn, **kw):  # noqa: ANN001, ANN003, ANN202
    import tests.voice.test_call_fixes as fx

    orig = fx.Brain
    fx.Brain = Brain  # the shared harness builds its brain from this name
    try:
        return _call(fn, **kw)
    finally:
        fx.Brain = orig


STATES = [State.CONSENT, State.ACTIVE, State.KEYPAD, State.DECLINED, State.TRANSFERRED,
          State.STAFF]  # fmt: skip
# state -> the brain call every key 1-9 leads to (0 = staff is tested elsewhere: H13-C5)
EXPECT = {
    State.CONSENT: {"1": "consent", "2": "consent"},  # other keys: the disclosure again
    State.ACTIVE: {},  # every key: a constrained reply ("final"), never the intent model
    State.KEYPAD: {},  # every key: the scheduling engine without the AI ("key_noai")
    State.DECLINED: {},
    State.TRANSFERRED: {},  # every key: the hold message
    State.STAFF: {},  # every key: shown to staff, staff-reply hold covers the wait
}
DEFAULT = {State.CONSENT: "disclosure", State.ACTIVE: "final", State.KEYPAD: "key_noai",
           State.DECLINED: "key_noai", State.TRANSFERRED: "staff_hold",
           State.STAFF: "staff_key"}  # fmt: skip


def test_v2_table_covers_every_state() -> None:
    assert set(STATES) | {State.ENDED} == set(State)


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("key", list("123456789"))
def test_v2_every_key_in_every_state_gets_its_prompt_and_never_transfers(state, key) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, state)
        if state is State.CONSENT:  # ADR 0041: while the question plays, a key just stops it
            await _until(lambda: not o.playing)
        n, n_started = len(brain.calls), len(speaker.started)
        await o.on_key(key)
        want = EXPECT[state].get(key, DEFAULT[state])
        assert any(c[0] == want for c in brain.calls[n:]), brain.calls[n:]
        assert not any(c[0] == "staff" for c in brain.calls[n:])  # only 0 / "staff" transfer
        if state is State.STAFF:
            await _until(lambda: "voice.staff_hold" in speaker.started[n_started:], 1.5)
        else:
            await _until(lambda: len(speaker.started) > n_started, 1.5)

    _pcall(run, staff_reply_hold_s=0.3)


def test_keypad_identity_by_typed_digits() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.KEYPAD)
        o.ident = {"step": "id", "id": None, "pending": ("slots", {"query": {}})}
        await o.on_digits("000101")
        assert ("heard", "id") in brain.calls and o.ident["step"] == "dob"
        await o.on_key("5")  # a single key is not an identity answer: the step again
        assert brain.calls[-1] == ("prompt", "dob")

    _pcall(run)


# -- V-3 -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["بھائی", "It's a very good part.", "ملکی ہے", "آئے",
                                  "Thank you."])  # fmt: skip
def test_v3_noise_fragments_and_hallucinations_are_never_acted_on(text) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.ACTIVE)
        await o.on_asr({"type": "final", "text": text, "avg_logprob": -0.4,
                        "no_speech_prob": 0.1, "duration_s": 0.8, "rms_dbfs": -30.0})  # fmt: skip
        assert any(c[0] == "unclear" for c in brain.calls)
        assert ("final", text) not in brain.calls

    _pcall(run)


CLEAR = ["haan", "doosra wala", "next", "fees", "book please", "chest pain",
         "I want to book an appointment for Friday"]  # fmt: skip


@pytest.mark.parametrize("text", CLEAR)
def test_v3_short_real_answers_stay_clear(text) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.ACTIVE)
        await o.on_asr({"type": "final", "text": text, "avg_logprob": -0.4,
                        "no_speech_prob": 0.1, "duration_s": 0.8, "rms_dbfs": -30.0})  # fmt: skip
        assert ("final", text) in brain.calls

    _pcall(run)


def test_v3_low_confidence_line_is_whispers_own() -> None:
    o = CallOrchestrator(Brain(), None, None)  # type: ignore[arg-type]
    ev = {"text": "I want to book an appointment", "avg_logprob": -1.1}
    assert "low_confidence" in o.unclear_reasons(ev)


# -- V-4 -----------------------------------------------------------------------------------------
def test_v4_clear_request_while_waiting_is_handled_and_request_stays() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.TRANSFERRED)
        await o.on_asr({"type": "final", "text": "I want to book an appointment for this Friday"})
        assert ("final", "I want to book an appointment for this Friday") in brain.calls
        assert o.state is State.ACTIVE and o._staff_waiting
        await o.end()  # hung up before staff joined: on the callback list
        assert brain.missed == ["voice.hung_up_waiting"]

    _pcall(run)


def test_v4_after_the_keypad_fallback_speech_returns_to_the_assistant() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.TRANSFERRED)
        await _until(lambda: o.state is State.KEYPAD, 2.0)  # nobody took it: keypad + callback
        assert o.listening_to_asr
        await o.on_asr({"type": "final", "text": "I want to book an appointment"})
        assert o.state is State.ACTIVE and ("final", "I want to book an appointment") in brain.calls

    _pcall(run)


def test_v4_keypad_with_the_ai_down_does_not_listen() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        assert o.state is State.KEYPAD and not o.listening_to_asr

    _pcall(run, keypad=True)


def test_v4_after_an_emergency_the_call_keeps_waiting_for_staff() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        brain.emergency_on = "chest pain"
        await _to_state(o, brain, speaker, State.ACTIVE)
        await o.on_asr({"type": "partial", "text": "chest pain"})
        await _until(lambda: o.state is State.TRANSFERRED)
        await o.on_asr({"type": "final", "text": "I want to book an appointment"})
        assert o.state is State.TRANSFERRED  # listen + monitor (ADR 0031 §4 (c)), no turn
        assert ("final", "I want to book an appointment") not in brain.calls

    _pcall(run)


def test_v4_with_staff_on_the_call_turns_are_monitored_not_answered() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.STAFF)
        await o.on_asr({"type": "final", "text": "my chest feels tight"})
        await _until(lambda: "my chest feels tight" in brain.monitored, 1.0)
        assert ("final", "my chest feels tight") not in brain.calls

    _pcall(run)


# -- language ------------------------------------------------------------------------------------
def test_spoken_switch_and_key_8_change_the_call_language() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.ACTIVE)
        await o.on_asr({"type": "final", "text": "Urdu mein baat karein"})
        assert ("switch_language", "ur") in brain.calls and o.language == "ur"
        await o.on_asr({"type": "final", "text": "English please"})
        assert o.language == "en"
        await o.on_key("8")
        await _until(lambda: o.language == "ur")
        assert any(a.get("mode") == "normal" for a in o.asr_ctl)  # ASR profile follows

    _pcall(run)
