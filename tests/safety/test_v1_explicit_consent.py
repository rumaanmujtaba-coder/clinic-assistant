"""V-1 (owner call 2026-12-22, ADR 0032 §1): transcript consent on a call is EXPLICIT. It is key 1 /
2, or a clear closed-list "yes" / "ji haan", given AFTER the caller has heard the consent question
(the first disclosure played to its end). A key pressed before that, speech over the disclosure
(it may be the call's own audio coming back), noise and "[unclear audio]" never count as consent.
Declining ("no") is honoured at any time: it is the safe direction (no AI, no transcript).
Orchestrator level with fake brains; no audio, GPU, database or model."""

from __future__ import annotations

import asyncio

import pytest

from services.voice.orchestrator import CallOrchestrator, State
from tests.voice.test_orchestrator import FakeBrain, FakeClient, FakeSpeaker

pytestmark = pytest.mark.safety


class Brain(FakeBrain):
    def event(self, kind, **detail):  # noqa: ANN001, ANN003, ANN201
        self._log("event", kind, detail.get("method"))


def _run(fn, chunk_s: float = 0.05):  # noqa: ANN001, ANN202
    async def main():  # noqa: ANN202
        b, sp, cl = Brain(), FakeSpeaker(chunks=6, chunk_s=chunk_s), FakeClient()
        o = CallOrchestrator(b, sp, cl, consent_wait_s=5)
        await o.start()
        try:
            await fn(o, b, sp)
        finally:
            await o.end()

    asyncio.run(main())


def _consented(b) -> bool:  # noqa: ANN001
    return any(c[0] == "consent" and c[1] is True for c in b.calls)


async def _heard(o: CallOrchestrator, timeout: float = 3.0) -> None:
    t = 0.0
    while not o._disclosure_heard and t < timeout:
        await asyncio.sleep(0.01)
        t += 0.01


def test_key_before_the_question_was_heard_is_never_consent() -> None:
    async def run(o, b, sp):  # noqa: ANN001, ANN202
        await asyncio.sleep(0.02)  # the English disclosure is playing
        for k in ("1", "2", "1"):
            await o.on_key(k)
        assert o.state is State.CONSENT and not _consented(b)
        assert ("event", "consent_early_key", "key") in b.calls
        assert o.playing  # the disclosure (the question) keeps playing; nothing is cut
        await _heard(o)
        await o.on_key("1")  # explicit, after the question: consent
        assert o.state is State.ACTIVE and ("consent", True, "key", "en") in b.calls

    _run(run)


@pytest.mark.parametrize("text", ["yes", "ji haan", "ok"])
def test_speech_over_the_disclosure_is_never_consent(text) -> None:  # noqa: ANN001
    async def run(o, b, sp):  # noqa: ANN001, ANN202
        await asyncio.sleep(0.02)
        await o.on_asr({"type": "speech_start"})  # echo of our own audio, or the caller
        assert o.playing  # the disclosure is not cut
        await o.on_asr({"type": "final", "text": text})
        assert o.state is State.CONSENT and not _consented(b)

    _run(run)


@pytest.mark.parametrize("text", ["yes", "ji haan"])
def test_yes_before_the_question_was_heard_is_never_consent(text) -> None:  # noqa: ANN001
    async def run(o, b, sp):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "final", "text": text})  # no speech_start: e.g. a late final
        assert o.state is State.CONSENT and not _consented(b)
        assert ("event", "consent_early_key", "speech") in b.calls

    _run(run)


@pytest.mark.parametrize("text", ["yes please thank you", "bhai", "", "haan ji haan bilkul ok"])
def test_after_the_question_only_a_closed_answer_consents(text) -> None:  # noqa: ANN001
    async def run(o, b, sp):  # noqa: ANN001, ANN202
        await _heard(o)
        while o.playing:
            await asyncio.sleep(0.01)
        await o.on_asr({"type": "final", "text": text, "avg_logprob": -0.3,
                        "no_speech_prob": 0.05, "duration_s": 0.9, "rms_dbfs": -28.0})  # fmt: skip
        assert o.state is State.CONSENT and not _consented(b)

    _run(run, chunk_s=0.01)


def test_clear_yes_after_the_question_consents() -> None:
    async def run(o, b, sp):  # noqa: ANN001, ANN202
        await _heard(o)
        while o.playing:
            await asyncio.sleep(0.01)
        await o.on_asr({"type": "final", "text": "ji haan", "avg_logprob": -0.3,
                        "no_speech_prob": 0.05, "duration_s": 0.9, "rms_dbfs": -28.0})  # fmt: skip
        assert o.state is State.ACTIVE and _consented(b)

    _run(run, chunk_s=0.01)


def test_no_declines_at_any_time() -> None:
    async def run(o, b, sp):  # noqa: ANN001, ANN202
        await o.on_asr({"type": "final", "text": "no"})
        assert o.state is State.DECLINED and not _consented(b)

    _run(run)
