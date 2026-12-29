"""ADR 0040: interruption by key only (the default), the "let me interrupt by speaking" switch,
replies that wait while the caller is speaking, and Whisper priming (OFF by default). Fakes only:
no audio, GPU, database or model."""

from __future__ import annotations

import asyncio

import pytest

from services.speech.asr_server import MAX_PROMPT_CHARS, prompt_of
from services.voice import asr_prompt
from services.voice.orchestrator import CallOrchestrator, State
from tests.voice.test_orchestrator import FakeBrain, FakeClient, FakeSpeaker, U, _idle


def _active(coro_fn, **kw) -> None:  # noqa: ANN001, ANN003
    async def main() -> None:
        brain, speaker, client = FakeBrain(), FakeSpeaker(**kw), FakeClient()
        o = CallOrchestrator(brain, speaker, client)
        await o.start()
        o._disclosure_heard = True  # V-1: the caller heard the question first
        await o.on_key("1")
        await _idle(o)
        assert o.state is State.ACTIVE
        speaker.started.clear()
        speaker.finished.clear()
        brain.calls.clear()
        try:
            await coro_fn(o, brain, speaker, client)
        finally:
            await o.end()

    asyncio.run(main())


async def _until(cond, timeout: float = 2.0) -> None:  # noqa: ANN001
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


def _finals(brain) -> list:  # noqa: ANN001
    return [c for c in brain.calls if c[0] == "final"]


def test_voice_does_not_cut_the_assistant_and_is_not_acted_on() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        assert o.speech_barge is False  # the default
        o.say([U("voice.menu")])
        await _until(lambda: speaker.started)
        await o.on_asr({"type": "speech_start", "audio_s": 1.0})
        await o.on_asr({"type": "partial", "text": "cancel my appointment"})
        await o.on_asr({"type": "final", "text": "cancel my appointment", "duration_s": 1.5})
        await _idle(o)
        assert speaker.finished == ["voice.menu"]  # played to its end; no "please repeat" after
        assert not _finals(brain)
        assert any(c[0] == "partial" for c in brain.calls)  # the red-flag rules still heard it

    _active(run, chunks=20)


def test_red_flag_spoken_over_the_assistant_still_interrupts_with_the_advice() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        brain.emergency_on = "chest pain"
        o.say([U("voice.menu")])
        await _until(lambda: speaker.started)
        await o.on_asr({"type": "speech_start", "audio_s": 1.0})
        await o.on_asr({"type": "partial", "text": "I have chest pain"})
        await _until(lambda: "safety.emergency_advice" in speaker.finished)
        assert "voice.menu" not in speaker.finished

    _active(run, chunks=20)


def test_a_key_cuts_the_assistant() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        o.say([U("voice.identity_ask_id")])
        await _until(lambda: speaker.started)
        await o.on_key("5")
        await _idle(o)
        assert "voice.identity_ask_id" not in speaker.finished

    _active(run, chunks=40)


@pytest.mark.parametrize("how", ["switch", "ptt"])
def test_the_switch_or_push_to_talk_lets_the_voice_interrupt(how) -> None:  # noqa: ANN001
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        from tests.voice.test_orchestrator import _no_grace

        _no_grace(o)
        if how == "switch":
            await o.set_speech_barge(True)
            assert ("event", "barge_mode", {"speech": True}) in brain.calls
        o.say([U("voice.menu")])
        await _until(lambda: speaker.started)
        ev = {"type": "speech_start", "audio_s": 1.0, **({"ptt": True} if how == "ptt" else {})}
        await o.on_asr(ev)
        await _idle(o)
        assert "voice.menu" not in speaker.finished

    _active(run, chunks=40)


def test_a_reply_waits_until_the_caller_has_finished_but_emergency_advice_never_does() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "speech_start", "audio_s": 1.0})
        o.say([U("voice.menu")])
        await asyncio.sleep(0.15)
        assert speaker.started == []  # held: the caller is speaking
        await o.on_asr({"type": "final", "text": "hello there please", "duration_s": 1.0})
        await _until(lambda: "voice.menu" in speaker.started)
        await _idle(o)
        speaker.started.clear()
        await o.on_asr({"type": "speech_start", "audio_s": 9.0})
        o.say([U("safety.emergency_advice"), U("safety.handoff_offer")])
        await _until(lambda: "safety.handoff_offer" in speaker.started)

    _active(run)


# -- Whisper priming ------------------------------------------------------------------------------
def test_priming_is_off_unless_switched_on(monkeypatch) -> None:
    monkeypatch.delenv("CLINIC_VOICE_ASR_PRIMING", raising=False)
    assert asr_prompt.enabled() is False
    monkeypatch.setenv("CLINIC_VOICE_ASR_PRIMING", "1")
    assert asr_prompt.enabled() is True


def test_prompt_has_names_and_specialties_whole_terms_only() -> None:
    text = asr_prompt.prompt_text([("Dr Synthetic Akhtar", "ڈاکٹر اختر", "general_practice"),
                                   ("Dr Synthetic Khan", None, "ent")])  # fmt: skip
    for term in ("appointment", "Dr Synthetic Akhtar", "ڈاکٹر اختر", "general practice", "ent"):
        assert term in text.split(", ")


def test_prompt_is_capped_without_cutting_a_name() -> None:
    names = [(f"Dr Synthetic Name{i:03d}", None, None) for i in range(200)]
    text = asr_prompt.prompt_text(names)
    assert len(text) <= asr_prompt.MAX_CHARS
    last = text.split(", ")[-1]
    assert last in {n for n, _u, _s in names}


def test_server_reads_the_prompt_message_safely() -> None:
    assert prompt_of({"type": "prompt", "text": " Dr  A,\nDr B "}) == "Dr A, Dr B"
    assert prompt_of({"type": "prompt", "text": ""}) is None
    assert prompt_of({"type": "prompt", "text": ["x"]}) is None
    assert len(prompt_of({"text": "a" * 5000})) == MAX_PROMPT_CHARS


# -- E-5 (owner call test 2026-12-28): * replays the menu without the AI ---------------------------
def _star(brain) -> None:  # noqa: ANN001
    brain.menu_replay = lambda language: (brain._log("menu_replay"), [U("voice.menu", language)])[1]


def test_star_plays_the_whole_menu_even_when_hammered_and_never_asks_the_model() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        _star(brain)
        for _ in range(8):
            await o.on_key("*")
            await asyncio.sleep(0.03)
        await _idle(o)
        assert speaker.finished == ["voice.menu"]
        assert not _finals(brain) and "voice.one_moment" not in speaker.started

    _active(run, chunks=25)


def test_star_does_not_wait_for_a_slow_model_turn_whose_late_reply_is_dropped() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        _star(brain)
        brain.final_delay, brain.final_reply = 0.6, ["voice.no_slots"]
        slow = asyncio.create_task(o.on_asr({"type": "final", "text": "is there a time free",
                                             "duration_s": 1.0}))  # fmt: skip
        await asyncio.sleep(0.1)
        await o.on_key("*")
        await _until(lambda: "voice.menu" in speaker.started, 0.3)
        await slow
        await _idle(o)
        assert "voice.menu" in speaker.finished and "voice.no_slots" not in speaker.started

    _active(run)
