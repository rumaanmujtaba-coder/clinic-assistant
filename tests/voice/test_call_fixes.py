"""Voice call fixes from the owner's manual testing (2026-12-22, ADR 0030), orchestrator level with
fake brains: item 1 (a key press in EVERY call state is never lost and leads to a prompt within
~1.5 s; queued during protected messages), item 2 (every call state has a timeout path: no dead
air), item 4 (barge-in profile while we speak, "[unclear audio]" never acted on), item 5 (key 0
transfer never waits on a model turn; hold message while waiting), item 8 (monitor on no-model
turns). No audio, GPU, database or model."""

from __future__ import annotations

import asyncio
import time

import pytest

from services.voice import audio_config
from services.voice.brain import VoiceTurn
from services.voice.orchestrator import PROTECTED, CallOrchestrator, State
from tests.voice.test_call_flows import Brain as FlowBrain
from tests.voice.test_orchestrator import FakeClient, FakeSpeaker, U

FAST = {"hold_s": 0.15, "give_up_s": 0.6, "reprompt_s": 0.3, "staff_hold_every_s": 0.25,
        "staff_reply_hold_s": 0.3, "staff_wait_s": 0.8, "max_speech_s": 0.5, "tick_s": 0.02,
        "consent_wait_s": 0.3, "staff_poll_s": 0.02}  # fmt: skip


class Brain(FlowBrain):
    def __init__(self) -> None:
        super().__init__()
        self.monitored: list[str] = []
        self.monitor_emergency = False

    def staff_hold(self, language):  # noqa: ANN001, ANN201
        self._log("staff_hold")
        return [U("voice.staff_hold", language)]

    def staff_key(self, digit):  # noqa: ANN001, ANN201
        self._log("staff_key", digit)

    def unclear(self, text, language, reasons):  # noqa: ANN001, ANN201
        self._log("unclear", text, tuple(reasons))
        return self.partial(text, language)

    def hold(self, language):  # noqa: ANN001, ANN201
        self._log("hold")
        return [U("voice.one_moment", language)]

    def turn_timeout(self, language):  # noqa: ANN001, ANN201
        self._log("turn_timeout")
        return [U("voice.transfer", language)]

    def final(self, text):  # noqa: ANN001, ANN201
        if self.final_delay:
            time.sleep(self.final_delay)
        return super().final(text)

    def monitor(self, text, language):  # noqa: ANN001, ANN201
        self._log("monitor", text)
        self.monitored.append(text)
        if self.monitor_emergency and not self.latched:
            self.latched = True
            return VoiceTurn([U("safety.emergency_advice"), U("safety.handoff_offer")],
                             "emergency", "monitor", True, True)  # fmt: skip
        return VoiceTurn([], "routine", "monitor")


async def _until(pred, timeout: float = 3.0) -> float:  # noqa: ANN001
    t0 = time.perf_counter()
    while not pred():
        if time.perf_counter() - t0 > timeout:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.005)
    return time.perf_counter() - t0


def _call(
    coro_fn,
    *,
    keypad: bool = False,
    rules_brain: bool = False,
    chunks: int = 2,  # noqa: ANN001, ANN202
    chunk_s: float = 0.01,
    **kw,
):  # noqa: ANN003
    async def main():  # noqa: ANN202
        brain, speaker, client = Brain(), FakeSpeaker(chunks=chunks, chunk_s=chunk_s), FakeClient()
        rb = Brain() if rules_brain else None
        ctl: list[dict] = []

        async def asr_control(msg: dict) -> None:
            ctl.append(msg)

        o = CallOrchestrator(brain, speaker, client, keypad=keypad, rules_brain=rb,
                             asr_control=asr_control, **{**FAST, **kw})  # fmt: skip
        o.asr_ctl = ctl  # type: ignore[attr-defined]
        await o.start()
        o._disclosure_heard = True  # V-1: the caller heard the question first
        try:
            await coro_fn(o, brain, speaker, client)
        finally:
            await o.end()

    asyncio.run(main())


async def _to_state(o: CallOrchestrator, brain: Brain, speaker: FakeSpeaker, state: State) -> None:
    """Drive a call into `state` the way a caller would."""
    if state is State.CONSENT:
        return
    if state is State.DECLINED:
        await o.on_asr({"type": "final", "text": "no"})
    else:
        await o.on_key("1")
    if state is State.KEYPAD:
        await o.keypad_mode("caller_choice")
    elif state is State.TRANSFERRED:
        await o.on_key("0")
    elif state is State.STAFF:
        brain.mode = "human"
        await _until(lambda: o.state is State.STAFF)
    await _until(lambda: not o.playing)
    assert o.state is state


# -- item 1: the reported bug -----------------------------------------------------------------
def test_item1_key_during_disclosure_then_echo_cut_never_ends_in_silence() -> None:
    """The owner's call (dev DB events, 2026-12-22): echo cut the disclosure, key 1 consented,
    a second false barge-in cut the menu and no final ever came -> dead air until hang-up."""

    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await asyncio.sleep(0.005)  # disclosure playing
        await o.on_asr({"type": "speech_start"})  # echo: cuts the disclosure
        await o.on_key("1")  # acts at once
        assert o.state is State.ACTIVE and ("consent", True, "key", "en") in brain.calls
        await _until(lambda: "voice.menu" in speaker.started, 1.5)
        await o.on_asr({"type": "speech_start"})  # echo again: the menu is cut, no final follows
        # no dead air: within max_speech + reprompt the caller is asked again, then keypad menu
        await _until(lambda: ("repeat",) in brain.calls, 2.0)
        await _until(lambda: o.state is State.KEYPAD, 3.0)
        assert ("keypad_menu", "no_response") in brain.calls

    _call(run, chunks=20, chunk_s=0.01)


# -- item 1: a key in every state ---------------------------------------------------------------
EXPECTED_KEY_PROMPT = {
    # state -> (key, the brain call that produces the next prompt)
    State.CONSENT: [("1", "consent"), ("2", "consent"), ("7", "disclosure")],
    State.ACTIVE: [("1", "final"), ("5", "final")],
    State.KEYPAD: [("1", "keypad_choice"), ("2", "keypad_choice"), ("9", "keypad_menu")],
    State.DECLINED: [("1", "keypad_choice"), ("4", "keypad_menu")],
    State.TRANSFERRED: [("3", "staff_hold")],
    State.STAFF: [("3", "staff_key")],
}


def test_item1_every_state_has_a_key_rule() -> None:
    assert set(EXPECTED_KEY_PROMPT) | {State.ENDED} == set(State)


KEY_CASES = [(s, k, c) for s, kc in EXPECTED_KEY_PROMPT.items() for k, c in kc]


@pytest.mark.parametrize(("state", "key", "call"), KEY_CASES)
def test_item1_key_in_every_state_leads_to_the_next_prompt_within_1_5_s(state, key, call) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, state)
        if state is State.CONSENT:  # ADR 0041: while the question plays, a key just stops it
            await _until(lambda: not o.playing)
        n_calls, n_started = len(brain.calls), len(speaker.started)
        t0 = time.perf_counter()
        await o.on_key(key)
        assert any(c[0] == call for c in brain.calls[n_calls:]), brain.calls[n_calls:]
        if state is State.STAFF:
            # staff hold the call: the AI is silent; the key is in the staff transcript and the
            # staff-reply hold message follows if staff do not answer (no dead air)
            await _until(lambda: "voice.staff_hold" in speaker.started[n_started:], 1.5)
        else:
            await _until(lambda: len(speaker.started) > n_started, 1.5)
        assert time.perf_counter() - t0 < 1.5

    _call(run, staff_reply_hold_s=0.3)


def test_item1_key_0_is_staff_in_every_state_within_1_5_s() -> None:
    for state in EXPECTED_KEY_PROMPT:

        async def run(o, brain, speaker, client, state=state):  # noqa: ANN001, ANN202
            await _to_state(o, brain, speaker, state)
            t0 = time.perf_counter()
            await o.on_key("0")
            assert brain.calls[-1][0] in ("staff", "monitor") or ("staff", "key") in brain.calls
            await _until(lambda: "voice.transfer" in speaker.started, 1.5)
            assert time.perf_counter() - t0 < 1.5

        _call(run)


def test_item1_key_during_a_protected_message_is_queued_then_acted_on() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain.emergency_on = "chest pain"
        await o.on_asr({"type": "partial", "text": "I have chest pain"})
        await _until(lambda: speaker.started[-1:] == ["safety.emergency_advice"])
        n = len(brain.calls)
        await o.on_key("5")  # during the emergency template: not lost, not cutting it
        assert o.pending_keys == ["5"] and not any(c[0] == "final" for c in brain.calls[n:])
        assert {"type": "stop"} not in client.events[-1:]
        await _until(lambda: not o.pending_keys, 3.0)
        # acted on only after the protected messages finished; since 2026-12-22 the call is
        # waiting for staff after the emergency advice (ADR 0030 §7 (c)): the key gets the hold
        assert speaker.finished.count("safety.emergency_advice") == 1
        assert o.state is State.TRANSFERRED
        assert any(c[0] == "staff_hold" for c in brain.calls[n:])
        # acted on only once the emergency template had been heard in full
        assert o.emergency_spoken and "safety.emergency_advice" in speaker.finished

    _call(run, chunks=10, chunk_s=0.02)
    assert "safety.emergency_advice" in PROTECTED


def test_item1_key_during_an_ordinary_message_acts_at_once() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await asyncio.sleep(0.02)  # the disclosure is playing (not protected)
        await o.on_key("2")
        assert o.state is State.ACTIVE and o.language == "ur" and not o.pending_keys
        assert {"type": "stop"} in client.events  # the disclosure was cut at once

    _call(run, chunks=20, chunk_s=0.02)


def test_item1_key_during_identity_step_reprompts_that_step() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.pending = ("book", {"slot": {}})
        await o.on_asr({"type": "final", "text": "book me in"})
        assert o.ident is not None
        await o.on_key("4")
        assert brain.calls[-1] == ("prompt", "id")
        await _until(lambda: speaker.started[-1:] == ["voice.identity_ask_id"])

    _call(run)


def test_item5_key_0_never_waits_for_a_model_turn_in_flight() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.final_delay = 3.0  # the shared 30B is stuck
        await o.feed({"type": "final", "text": "I need an appointment"})
        await asyncio.sleep(0.05)
        t0 = time.perf_counter()
        await o.on_key("0")
        await _until(lambda: "voice.transfer" in speaker.started, 1.5)
        assert time.perf_counter() - t0 < 1.5 and o.state is State.TRANSFERRED

    _call(run, rules_brain=True, give_up_s=10.0)


# -- item 2: no dead air in any state -----------------------------------------------------------
TIMEOUT_TESTS = {
    State.CONSENT: "test_no_answer_asks_again_then_declines (test_orchestrator.py)",
    State.ACTIVE: "test_item2_active_silence_reprompts_then_keypad",
    State.KEYPAD: "test_item2_keypad_and_declined_silence_menu_then_staff",
    State.DECLINED: "test_item2_keypad_and_declined_silence_menu_then_staff",
    State.TRANSFERRED: "test_item2_waiting_for_staff_hold_messages_then_keypad_and_callback",
    State.STAFF: "test_item2_staff_holding_the_call_hold_message_if_staff_silent",
    State.ENDED: "(nothing to say: the call is over)",
}


def test_item2_every_call_state_has_a_timeout_path() -> None:
    assert set(TIMEOUT_TESTS) == set(State)
    here = globals()
    for name in TIMEOUT_TESTS.values():
        if name.startswith("test_item2"):
            assert name in here, name


def test_item2_active_silence_reprompts_then_keypad() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: ("repeat",) in brain.calls, 1.5)
        await _until(lambda: o.state is State.KEYPAD, 1.5)
        # the menu is queued before the state changes; wait for the player to start it
        await _until(lambda: speaker.started[-1:] == ["voice.keypad_menu"], 1.0)
        assert speaker.started[-1] == "voice.keypad_menu"

    _call(run)


@pytest.mark.parametrize("state", [State.KEYPAD, State.DECLINED])
def test_item2_keypad_and_declined_silence_menu_then_staff(state) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, state)
        n = len(brain.calls)
        await _until(lambda: any(c[0] == "keypad_menu" for c in brain.calls[n:]), 1.5)
        await _until(lambda: ("staff", "no_response") in brain.calls, 1.5)
        await _until(lambda: "voice.transfer" in speaker.started)

    _call(run)


def test_item2_waiting_for_staff_hold_messages_then_keypad_and_callback() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_key("0")
        await _until(lambda: speaker.started.count("voice.staff_hold") >= 2, 2.0)
        await _until(lambda: o.state is State.KEYPAD, 2.0)
        # nobody took the call: keypad menu + callback-queue entry (reason staff_unavailable)
        assert ("keypad_menu", "staff_unavailable") in brain.calls

    _call(run)


def test_item2_staff_holding_the_call_hold_message_if_staff_silent() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.STAFF)
        n = len(speaker.started)
        await o.on_asr({"type": "final", "text": "hello is anyone there"})
        assert ("listen", "hello is anyone there") in brain.calls
        await _until(lambda: "voice.staff_hold" in speaker.started[n:], 1.5)
        assert speaker.started[n:].count("voice.staff_hold") == 1  # once per caller turn

    _call(run)


def test_item2_silence_after_the_emergency_advice_goes_to_staff_not_a_reprompt() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.emergency_on = "chest pain"
        await o.on_asr({"type": "partial", "text": "chest pain"})
        # Since 2026-12-22 (ADR 0030 §7 (c), owner): the call goes to staff right after the
        # emergency advice, so silence never reaches a re-prompt.
        await _until(lambda: o.state is State.TRANSFERRED, 3.0)
        assert ("repeat",) not in brain.calls

    _call(run)


def test_item2_a_turn_that_never_ends_counts_as_silence() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: not o.playing)
        await o.on_asr({"type": "speech_start"})  # steady noise: no final ever comes
        await _until(lambda: ("repeat",) in brain.calls, 2.0)

    _call(run)


def test_item2_turn_watchdog_still_holds_then_hands_off() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        brain.final_delay = 2.0
        await o.feed({"type": "final", "text": "book please"})
        await _until(lambda: "voice.one_moment" in speaker.started, 0.5)
        await _until(lambda: o.state is State.TRANSFERRED, 1.5)

    _call(run, rules_brain=True)


# -- item 4: barge-in profile and unclear audio ---------------------------------------------------
def test_item4_barge_profile_while_speaking_per_language_profile_otherwise() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _until(lambda: any(m["mode"] == "barge" for m in o.asr_ctl))
        await o.on_key("2")  # Urdu
        await _until(lambda: not o.playing)
        ur = audio_config.DEFAULTS["ur"]
        # V-6: the barge profile stays for the echo tail (`barge_tail_ms`), then normal
        await _until(lambda: o.asr_ctl[-1]["mode"] == "normal")
        last = o.asr_ctl[-1]
        assert last["mode"] == "normal" and last["threshold"] == ur.vad.threshold
        assert last["min_rms_dbfs"] == ur.vad.min_rms_dbfs
        barge = [m for m in o.asr_ctl if m["mode"] == "barge"]
        assert all(m["threshold"] >= 0.8 and m["min_speech_ms"] >= 400 for m in barge)

    _call(run, reprompt_s=5.0)  # no re-prompt inside the echo tail (real value: 8 s)


@pytest.mark.parametrize("ev", [
    {"text": "It's a very good thing.", "no_speech_prob": 0.8, "avg_logprob": -1.3},
    {"text": "ہاں ہاں ہاں", "avg_logprob": -2.1},
    {"text": "thank you", "duration_s": 0.1},
    {"text": "okay", "rms_dbfs": -62.0},
    {"text": "yes yes yes yes yes yes", "suspect": True},
])  # fmt: skip
def test_item4_unclear_finals_are_never_acted_on(ev) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_asr({"type": "final", **ev})
        assert not any(c[0] == "final" for c in brain.calls), "acted on unclear audio"
        assert any(c[0] == "unclear" and c[1] == ev["text"] for c in brain.calls)
        assert ("repeat",) in brain.calls

    _call(run)


def test_item4_unclear_while_staff_hold_the_call_is_recorded_not_spoken_to() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _to_state(o, brain, speaker, State.STAFF)
        await o.on_asr({"type": "final", "text": "It's a very good thing.",
                        "no_speech_prob": 0.9, "avg_logprob": -1.2})  # fmt: skip
        assert any(c[0] == "unclear" for c in brain.calls)
        assert not any(c[0] == "listen" for c in brain.calls) and ("repeat",) not in brain.calls

    _call(run)


def test_item4_speech_over_a_protected_message_is_unclear() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain.emergency_on = "chest pain"
        await o.on_asr({"type": "partial", "text": "chest pain"})
        await _until(lambda: o.current is not None)
        await o.on_asr({"type": "speech_start"})  # not cut (protected)
        await o.on_asr({"type": "final", "text": "call one one two two"})
        assert any(c[0] == "unclear" and "over_protected_audio" in c[2] for c in brain.calls)
        assert ("final", "call one one two two") not in brain.calls

    _call(run, chunks=20, chunk_s=0.02)


def test_item4_clear_final_is_a_normal_turn() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_asr({"type": "final", "text": "I want to book", "no_speech_prob": 0.05,
                        "avg_logprob": -0.3, "duration_s": 1.2, "rms_dbfs": -28.0})  # fmt: skip
        assert ("final", "I want to book") in brain.calls

    _call(run)


# -- item 8: continuous monitoring on no-model paths ----------------------------------------------
def test_item8_monitor_runs_on_staff_request_and_on_turns_with_staff() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_key("0")
        await _until(lambda: brain.monitored, 1.0)
        assert brain.monitored[0] == "I would like to speak to a member of staff."
        # V-4 (owner 2026-12-22): nobody has joined yet, so a clear request gets a FULL turn
        # (rules, classifier, guard B, intent) instead of monitoring only; the staff request
        # stays queued. With staff on the call, turns are monitored (test below).
        await o.on_asr({"type": "final", "text": "my chest feels tight"})
        await _until(lambda: ("final", "my chest feels tight") in brain.calls, 1.0)
        assert o.state is State.ACTIVE and o._staff_waiting

    _call(run)


def test_item7_an_ordinary_turn_while_waiting_for_staff_does_not_mute_a_later_emergency() -> None:
    """Call-specific emergency bug found here (ADR 0030 §7): any turn while waiting for staff
    used to mark the emergency template as already spoken."""

    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_key("0")
        await o.on_asr({"type": "final", "text": "hello"})
        assert not o.emergency_spoken
        brain.emergency_on = "chest pain"
        await o.on_asr({"type": "partial", "text": "now I have chest pain"})
        await _until(lambda: "safety.emergency_advice" in speaker.started, 1.5)

    _call(run)


def test_item8_monitor_emergency_is_spoken_at_once() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_key("0")
        brain.monitor_emergency = True
        await o.on_asr({"type": "final", "text": "it really hurts here"})
        await _until(lambda: "safety.emergency_advice" in speaker.started, 1.5)
        assert {"type": "emergency"} in client.events

    _call(run)


def test_item8_no_monitor_before_consent_after_decline_or_without_ai() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("0")  # before consent
        await asyncio.sleep(0.1)
        assert brain.monitored == []

    _call(run)

    async def run2(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_key("0")
        await asyncio.sleep(0.1)
        assert brain.monitored == []

    _call(run2, keypad=True)
