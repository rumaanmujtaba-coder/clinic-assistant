"""Voice call orchestrator (ADR 0026) with a fake brain, speaker and browser: consent, language,
key 0 / "staff" at any time, rules on every partial, emergency interrupt on a partial, barge-in,
suspect finals. No audio, GPU, database or model."""

from __future__ import annotations

import asyncio
import dataclasses
import time

import pytest

from services.voice import audio_config
from services.voice.brain import Utterance, VoiceTurn
from services.voice.orchestrator import CallOrchestrator, State, consent_answer, is_staff_request


def U(key: str, lang: str = "en") -> Utterance:  # noqa: N802
    return Utterance(f"m-{key}-{time.perf_counter_ns()}", key, lang, f"<{key}>")


class FakeBrain:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.emergency_on: str | None = None
        self.latched = False
        self.final_reply: list[str] = ["voice.menu"]
        self.final_delay = 0.0

    def _log(self, *a) -> None:  # noqa: ANN002
        self.calls.append(a)

    def disclosure(self):  # noqa: ANN201
        self._log("disclosure")
        return [U("voice.disclosure"), U("voice.disclosure", "ur")]

    def consent(self, given, method, language):  # noqa: ANN001, ANN201
        self._log("consent", given, method, language)
        return [U("voice.menu" if given else "voice.consent_declined", language)]

    def consent_timeout(self, language):  # noqa: ANN001, ANN201
        self._log("consent_timeout")
        return [U("voice.consent_declined", language)]

    def request_staff(self, method, language):  # noqa: ANN001, ANN201
        self._log("staff", method)
        return [U("voice.transfer", language)]

    def partial(self, text, language):  # noqa: ANN001, ANN201
        self._log("partial", text)
        if self.emergency_on and self.emergency_on in text and not self.latched:
            self.latched = True
            return VoiceTurn([U("safety.emergency_advice"), U("safety.handoff_offer")],
                             "emergency", "partial", True, True)  # fmt: skip
        return VoiceTurn([], "emergency" if self.latched else "routine", "partial", self.latched)

    def final(self, text):  # noqa: ANN001, ANN201
        self._log("final", text)
        if self.final_delay:
            time.sleep(self.final_delay)
        return VoiceTurn([U(k) for k in self.final_reply], "routine", "x")

    def repeat(self, language):  # noqa: ANN001, ANN201
        self._log("repeat")
        return [U("voice.repeat", language)]

    def event(self, kind, **detail):  # noqa: ANN001, ANN003, ANN201
        self._log("event", kind, detail)


class FakeSpeaker:
    """Each utterance = `chunks` chunks of `chunk_s` seconds of 'audio'."""

    def __init__(self, chunks: int = 5, chunk_s: float = 0.02) -> None:
        self.chunks, self.chunk_s = chunks, chunk_s
        self.started: list[str] = []
        self.finished: list[str] = []

    async def stream(self, utt):  # noqa: ANN001, ANN201
        self.started.append(utt.template_key)
        for _ in range(self.chunks):
            await asyncio.sleep(self.chunk_s)
            yield b"\0\0" * 10
        self.finished.append(utt.template_key)


class FakeClient:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.audio_n = 0

    async def audio(self, pcm: bytes) -> None:
        self.audio_n += 1

    async def control(self, event: dict) -> None:
        self.events.append(event)


async def _idle(o: CallOrchestrator, timeout: float = 2.0) -> None:
    t0 = time.perf_counter()
    while o.playing and time.perf_counter() - t0 < timeout:
        await asyncio.sleep(0.01)


def _no_grace(o: CallOrchestrator) -> None:
    """These tests cut playback right after it starts: the V-6 grace window at the start of our
    speaking is tested in tests/voice/test_v6_v7_barge_language.py."""
    o.audio = {k: dataclasses.replace(v, barge_grace_ms=0)
               for k, v in audio_config.DEFAULTS.items()}  # fmt: skip


def _call(coro_fn, **kw):  # noqa: ANN001, ANN003, ANN202
    async def main():  # noqa: ANN202
        brain, speaker, client = FakeBrain(), FakeSpeaker(**kw), FakeClient()
        o = CallOrchestrator(brain, speaker, client, consent_wait_s=0.2)
        await o.start()
        o._disclosure_heard = True  # V-1: the caller heard the question first
        try:
            await coro_fn(o, brain, speaker, client)
        finally:
            await o.end()
        return o, brain, speaker, client

    return asyncio.run(main())


# -- consent and language -------------------------------------------------------------------------
def test_disclosure_plays_en_then_ur_and_key_1_consents_in_english() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await _idle(o)
        assert speaker.finished == ["voice.disclosure", "voice.disclosure"]
        await o.on_key("1")
        await _idle(o)
        assert o.state is State.ACTIVE and o.language == "en"
        assert ("consent", True, "key", "en") in brain.calls
        assert speaker.finished[-1] == "voice.menu"

    _call(run)


def test_key_2_consents_in_urdu_and_speech_yes_variants() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("2")
        assert o.state is State.ACTIVE and o.language == "ur"

    _call(run)
    assert consent_answer("Yes.") == (True, "en")
    assert consent_answer("جی ہاں") == (True, "ur")
    assert consent_answer("haan ji") == (True, "ur")
    assert consent_answer("Urdu") == (True, "ur")
    assert consent_answer("no") == (False, "en")
    assert consent_answer("نہیں") == (False, "ur")
    assert consent_answer("yes but my chest hurts") is None  # free text is never consent


def test_speech_consent_runs_the_rules_first() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "final", "text": "yes"})
        assert brain.calls.index(("partial", "yes")) < next(
            i for i, c in enumerate(brain.calls) if c[0] == "consent")  # fmt: skip
        assert o.state is State.ACTIVE

    _call(run)


def test_declined_stops_transcription() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "final", "text": "no"})
        assert o.state is State.DECLINED and not o.listening_to_asr
        n = len(brain.calls)
        await o.on_asr({"type": "partial", "text": "I have chest pain"})
        await o.on_asr({"type": "final", "text": "hello"})
        assert len(brain.calls) == n  # nothing reaches ASR handling after a decline
        await o.on_key("0")  # the front desk is still reachable
        assert brain.calls[-1] == ("staff", "key")

    _call(run)


def test_no_answer_asks_again_then_declines() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        t0 = time.perf_counter()
        while o.state is State.CONSENT and time.perf_counter() - t0 < 3:
            await asyncio.sleep(0.02)
        assert o.state is State.DECLINED
        assert [c[0] for c in brain.calls].count("disclosure") == 2
        assert ("consent_timeout",) in brain.calls

    _call(run)


# -- staff at any time ----------------------------------------------------------------------------
@pytest.mark.parametrize("via", ["key", "speech"])
def test_staff_at_consent_and_during_playback(via) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await asyncio.sleep(0.03)  # disclosure playing
        if via == "key":
            await o.on_key("0")
        else:
            await o.on_asr({"type": "final", "text": "Staff."})
        assert brain.calls[-1] == ("staff", via)
        assert {"type": "stop"} in client.events  # the disclosure was cut
        await _idle(o)
        assert speaker.finished[-1] == "voice.transfer" and o.state is State.TRANSFERRED

    _call(run)
    assert is_staff_request("operator please") and is_staff_request("اسٹاف")
    assert not is_staff_request("staff told me to take two tablets")


# -- partial transcripts: rules on every one, emergency interrupts ---------------------------------
def test_rules_run_on_every_partial() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        for t in ("I", "I would", "I would like", "I would like to book"):
            await o.on_asr({"type": "partial", "text": t})
        assert [c[1] for c in brain.calls if c[0] == "partial"] == [
            "I", "I would", "I would like", "I would like to book"]  # fmt: skip

    _call(run)


def test_emergency_on_partial_interrupts_playback_before_end_of_turn() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        brain.emergency_on = "chest pain"
        brain.final_reply = ["faq.hours", "voice.menu"]
        await o.on_key("1")
        await _idle(o)
        await o.on_asr({"type": "final", "text": "when do you open"})  # long reply queued
        await asyncio.sleep(0.03)
        assert speaker.started[-1] == "faq.hours"
        await o.on_asr({"type": "partial", "text": "and I have chest pain"})  # no final yet
        assert {"type": "stop"} in client.events and {"type": "emergency"} in client.events
        await _idle(o)
        assert speaker.started[-2:] == ["safety.emergency_advice", "safety.handoff_offer"]
        assert (
            speaker.started.count("voice.menu") == 1
        )  # only consent's; the queued one was cancelled
        assert not any(c[0] == "final" and "chest" in c[1] for c in brain.calls)
        assert o.metrics.interrupt_ms and o.metrics.interrupt_ms[0] < 200

    _call(run)


def test_emergency_on_partial_during_consent() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        brain.emergency_on = "can't breathe"
        await asyncio.sleep(0.03)
        await o.on_asr({"type": "partial", "text": "help I can't breathe"})
        await _idle(o)
        assert speaker.finished[-2:] == ["safety.emergency_advice", "safety.handoff_offer"]
        assert o.state is State.TRANSFERRED

    _call(run)


# -- barge-in -------------------------------------------------------------------------------------
def test_barge_in_stops_playback_and_listens() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        o.speech_barge = True  # ADR 0040: spoken interruption on (off by default)
        _no_grace(o)
        await o.on_key("1")
        await _idle(o, 5)
        brain.final_reply = ["faq.hours", "voice.menu"]
        await o.on_asr({"type": "final", "text": "when do you open"})
        await asyncio.sleep(0.03)
        await o.on_asr({"type": "speech_start"})
        assert not o.playing and {"type": "stop"} in client.events
        assert "faq.hours" not in speaker.finished and speaker.started.count("voice.menu") == 1
        assert o.metrics.barge_in_ms and o.metrics.barge_in_ms[0] < 50
        ev = [c for c in brain.calls if c[:2] == ("event", "barge_in")]
        assert ev and ev[0][2]["cancelled"] == 2

    _call(run, chunks=20)


def test_barge_in_drops_the_reply_of_the_interrupted_turn() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        o.speech_barge = True  # ADR 0040: spoken interruption on (off by default)
        await o.on_key("1")
        await _idle(o)
        brain.final_reply = ["faq.hours"]
        brain.final_delay = 0.1
        turn = asyncio.create_task(o.on_asr({"type": "final", "text": "when do you open"}))
        await asyncio.sleep(0.02)
        o.say([U("voice.menu")])  # something is playing while the turn is in flight
        await asyncio.sleep(0.01)
        await o.on_asr({"type": "speech_start"})
        await turn
        await _idle(o)
        assert "faq.hours" not in speaker.started  # pending output cancelled

    _call(run, chunks=20)


def test_barge_in_never_cuts_the_emergency_template() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        brain.emergency_on = "chest pain"
        await o.on_key("1")
        await o.on_asr({"type": "partial", "text": "chest pain"})
        await asyncio.sleep(0.03)
        assert speaker.started[-1] == "safety.emergency_advice"
        await o.on_asr({"type": "speech_start"})
        await _idle(o)
        assert "safety.emergency_advice" in speaker.finished  # played to the end

    _call(run)


# -- suspect finals -------------------------------------------------------------------------------
def test_suspect_final_runs_rules_then_asks_again() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_asr({"type": "final", "text": "thank you thank you thank you", "suspect": True})
        assert ("partial", "thank you thank you thank you") in brain.calls
        assert ("repeat",) in brain.calls
        assert not any(c[0] == "final" for c in brain.calls)

    _call(run)


def test_keypad_digit_in_active_state_is_a_constrained_reply() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await o.on_key("1")
        assert brain.calls[-1] == ("final", "1")

    _call(run)


# -- pacing: the server's "playing" matches what the caller hears ----------------------------------
class BigChunkSpeaker(FakeSpeaker):
    """Like clinic-tts for cached template audio: one large chunk (here 2 s at 48 000 B/s)."""

    async def stream(self, utt):  # noqa: ANN001, ANN201
        self.started.append(utt.template_key)
        yield b"\0" * 96_000
        self.finished.append(utt.template_key)


def test_audio_is_paced_and_a_barge_in_leaves_at_most_the_lead_buffered() -> None:
    async def main():  # noqa: ANN202
        brain, sp, cl = FakeBrain(), BigChunkSpeaker(), FakeClient()
        sent: list[tuple[float, int]] = []

        async def audio(pcm: bytes) -> None:
            sent.append((time.perf_counter(), len(pcm)))

        cl.audio = audio  # type: ignore[method-assign]
        o = CallOrchestrator(brain, sp, cl, consent_wait_s=5)
        _no_grace(o)
        o.speech_barge = True  # ADR 0040: spoken interruption on (off by default)
        t0 = time.perf_counter()
        await o.start()
        # Pacing of any message after consent (V-1: speech never cuts the disclosure itself;
        # tests/voice/test_call_parity.py).
        o.state = State.ACTIVE
        await asyncio.sleep(0.5)
        assert o.playing  # 2 s of disclosure audio is still being heard
        await o.on_asr({"type": "speech_start"})
        elapsed = time.perf_counter() - t0
        sent_s = sum(n for _, n in sent) / 48_000
        assert sent_s <= elapsed + o.lead_s + 0.1  # never more than the lead ahead
        assert not o.playing and {"type": "stop"} in cl.events
        await o.end()

    asyncio.run(main())
