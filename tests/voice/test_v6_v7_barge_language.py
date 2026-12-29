"""Owner call test 2026-12-23: V-6 (barge-in on echo, noise and short sounds while the assistant
speaks) and V-7 (replies switching between Urdu and English on their own).

V-6: the per-language barge profile (sustained speech, energy, threshold), the grace at the start
of our speaking, the echo tail after it, and the config override. Pure Python plus fake brains:
no audio, GPU or model. V-7: a call stays in the chosen language; only key 8 or a closed-list
phrase switches it; chat keeps per-message language. The brain tests use Postgres (fakes, no
model)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import time

import psycopg
import pytest

from services.chat.engine import ChatEngine, Conversation, create_conversation
from services.voice import audio_config
from services.voice import brain as vb
from services.voice.brain import VoiceBrain
from services.voice.orchestrator import CallOrchestrator, State
from services.voice.vad import FRAME_S, Endpointer
from tests.chat.fixtures import FakeIntent, fake_models
from tests.voice.test_call_fixes import FAST, Brain, _until
from tests.voice.test_orchestrator import FakeClient, FakeSpeaker

LOUD = (0.97, -24.0)  # clear speech into the phone (close talk after AGC)


def _frames(ms: int, p: float, db: float) -> list[tuple[float, float]]:
    return [(p, db)] * round(ms / 1000 / FRAME_S)


def _barge(lang: str) -> Endpointer:
    return Endpointer(**audio_config.DEFAULTS[lang].barge.params())


def _starts(ep: Endpointer, frames) -> list:  # noqa: ANN001
    return [e for p, db in frames if (e := ep.push(p, db)) and e.kind == "speech_start"]


# -- V-6: the barge profile itself ---------------------------------------------------------------
@pytest.mark.parametrize("lang", ["en", "ur"])
@pytest.mark.parametrize("sound", [
    _frames(400, *LOUD),  # a cough, "yes", "ji", a door: loud but short
    _frames(480, *LOUD),  # a back-channel ("haan ji", "okay sure"; U-4 2026-12-24: < 500 ms)
    _frames(2000, 0.8, -28.0),  # echo / noise that Silero is not sure about
    _frames(2000, 0.97, -34.0),  # speech-like echo residue / room speech below the floor
    # two short sounds with a real pause between them never add up
    _frames(350, *LOUD) + _frames(200, 0.1, -60.0) + _frames(350, *LOUD),
])  # fmt: skip
def test_v6_sounds_below_the_barge_thresholds_never_barge_in(lang, sound) -> None:  # noqa: ANN001
    assert _starts(_barge(lang), sound) == []


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_v6_sustained_clear_speech_still_barges_in(lang) -> None:  # noqa: ANN001
    b = audio_config.DEFAULTS[lang].barge
    ep = _barge(lang)
    fired = [ep.now_s for p, db in _frames(1200, *LOUD) if ep.push(p, db)]
    assert len(fired) == 1
    # ... as soon as the language's minimum of sustained speech is reached
    assert abs(fired[0] - b.min_speech_ms / 1000) <= FRAME_S


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_v6_real_speech_with_short_dips_between_syllables_still_barges_in(lang) -> None:  # noqa: ANN001
    # every ~200 ms one or two frames dip (stop consonant / low energy): not a pause
    syllables = (_frames(160, *LOUD) + [(0.4, -45.0)]
                 + _frames(160, *LOUD) + [(0.6, -38.0), (0.5, -40.0)]) * 4  # fmt: skip
    ev = _starts(_barge(lang), syllables)
    assert len(ev) == 1
    assert ev[0].audio_s == pytest.approx(0.0, abs=FRAME_S)  # the onset starts at the first word


def test_v6_values_per_language() -> None:
    """U-4 (owner call test 2026-12-24, ADR 0038 §10): between V-6's strict values and the
    earlier ones (0.8 / 400 ms / -35 dBFS / no grace)."""
    en, ur = audio_config.DEFAULTS["en"], audio_config.DEFAULTS["ur"]
    for la in (en, ur):
        b = la.barge
        assert b.threshold == 0.82 and b.min_rms_dbfs == -33.0
        assert 0.8 < b.threshold < 0.85 and -35.0 < b.min_rms_dbfs < -32.0
        assert b.onset_gap_ms == 64
        # stricter than while the caller has the floor, in every respect
        assert b.threshold > la.vad.threshold and b.min_speech_ms > la.vad.min_speech_ms
        assert b.min_rms_dbfs > la.vad.min_rms_dbfs and la.vad.onset_gap_ms == 0
        assert la.barge_grace_ms == 700 and la.barge_tail_ms == 400
    # Urdu back-channels ("ji", "haan ji", "achha") while we speak: longer minimum
    assert ur.barge.min_speech_ms > en.barge.min_speech_ms
    assert en.barge.min_speech_ms == 500 and ur.barge.min_speech_ms == 600
    assert 400 < en.barge.min_speech_ms < 600 and 400 < ur.barge.min_speech_ms < 700


def test_v6_normal_profile_unchanged() -> None:
    """The caller's own turns (normal profile) are exactly as ADR 0030 §3 set them."""
    en, ur = audio_config.DEFAULTS["en"].vad, audio_config.DEFAULTS["ur"].vad
    assert (en.threshold, en.min_speech_ms, en.min_rms_dbfs) == (0.5, 250, -50.0)
    assert (ur.threshold, ur.min_speech_ms, ur.min_rms_dbfs) == (0.6, 300, -45.0)


def test_v6_config_override_still_works(tmp_path) -> None:  # noqa: ANN001
    f = tmp_path / "audio.json"
    f.write_text(json.dumps({"ur": {"barge": {"min_speech_ms": 800, "onset_gap_ms": 96},
                                    "barge_grace_ms": 600, "barge_tail_ms": 250}}))  # fmt: skip
    cfg = audio_config.load(str(f))
    assert cfg["ur"].barge.min_speech_ms == 800 and cfg["ur"].barge.onset_gap_ms == 96
    assert cfg["ur"].barge_grace_ms == 600 and cfg["ur"].barge_tail_ms == 250
    assert cfg["ur"].barge.threshold == audio_config.DEFAULTS["ur"].barge.threshold
    assert cfg["en"] == audio_config.DEFAULTS["en"]


@pytest.mark.parametrize("bad", [
    {"en": {"barge": {"onset_gap_ms": 900}}},
    {"en": {"barge_grace_ms": -1}},
    {"ur": {"barge_tail_ms": 5000}},
    {"ur": {"barge_grace": 500}},
])  # fmt: skip
def test_v6_bad_override_is_refused(tmp_path, bad) -> None:  # noqa: ANN001
    f = tmp_path / "audio.json"
    f.write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        audio_config.load(str(f))


def test_v6_clinic_asr_accepts_the_gap_and_keeps_the_whole_onset() -> None:
    pytest.importorskip("fastapi")
    from services.speech.asr_server import (
        ONSET_KEEP_FRAMES,
        PREROLL_FRAMES,
        onset_frames,
        vad_kwargs,
    )

    kw = vad_kwargs({"type": "vad", "mode": "barge", **audio_config.DEFAULTS["ur"].barge.params()})
    assert kw["onset_gap_ms"] == 64
    Endpointer().configure(**kw)
    # a short (normal-profile) onset keeps the 320 ms lead exactly as before
    assert onset_frames(10.0, 10.0 - 8 * FRAME_S, 80) == PREROLL_FRAMES
    # a 700 ms barge-in onset is kept whole (its first word is in the transcript)
    n = round(0.7 / FRAME_S)
    assert onset_frames(10.0, 10.0 - n * FRAME_S, 80) == n - 1 + 3
    assert onset_frames(10.0, 10.0 - n * FRAME_S, 5) == 5  # never more than was kept
    assert ONSET_KEEP_FRAMES * FRAME_S >= 2.0 + 0.32


# -- V-6: grace at the start of our speaking, echo tail after it ----------------------------------
def _call(coro_fn, *, audio=None, chunks: int = 40, chunk_s: float = 0.02, **kw):  # noqa: ANN001, ANN003, ANN202
    async def main():  # noqa: ANN202
        brain, speaker, client = Brain(), FakeSpeaker(chunks=chunks, chunk_s=chunk_s), FakeClient()
        ctl: list[dict] = []

        async def asr_control(msg: dict) -> None:
            ctl.append(msg)

        o = CallOrchestrator(brain, speaker, client, asr_control=asr_control, audio=audio,
                             **{**FAST, **kw})  # fmt: skip
        o.asr_ctl = ctl  # type: ignore[attr-defined]
        await o.start()
        o._disclosure_heard = True
        try:
            await coro_fn(o, brain, speaker, client)
        finally:
            await o.end()

    asyncio.run(main())


def _audio(grace_ms: int, tail_ms: int = 0) -> dict:
    return {k: dataclasses.replace(v, barge_grace_ms=grace_ms, barge_tail_ms=tail_ms)
            for k, v in audio_config.DEFAULTS.items()}  # fmt: skip


def test_v6_speech_in_the_grace_window_does_not_cut_and_is_not_acted_on() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        o.speech_barge = True  # ADR 0040: spoken interruption on (off by default)
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain.final_reply = ["faq.hours", "voice.menu"]
        await o.on_asr({"type": "final", "text": "when do you open"})
        await _until(lambda: o.current is not None and o._speaking_since is not None)
        stops = client.events.count({"type": "stop"})
        await o.on_asr({"type": "speech_start"})  # echo onset: 0.0x s into our speaking
        assert o.playing and client.events.count({"type": "stop"}) == stops
        ev = [c for c in brain.calls if c[:2] == ("event", "barge_in")]
        assert ev and ev[-1][2]["grace_kept"] is True and ev[-1][2]["cancelled"] == 0
        n_repeat = brain.calls.count(("repeat",))
        await o.on_asr({"type": "final", "text": "when do you open"})  # our own words back
        assert any(c[0] == "unclear" and "barge_grace" in c[2] for c in brain.calls)
        assert brain.calls.count(("repeat",)) == n_repeat  # we have just asked: no "repeat"
        assert sum(1 for c in brain.calls if c[0] == "final") == 1  # never acted on
        # it may still be the caller: rules ran (unclear), and the classifier sees it (monitor)
        await _until(lambda: "when do you open" in brain.monitored)
        await _until(lambda: not o.playing)
        assert "faq.hours" in speaker.finished and "voice.menu" in speaker.finished

    _call(run, audio=_audio(grace_ms=3000))


def test_v6_sustained_speech_after_the_grace_window_still_barges_in() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        o.speech_barge = True  # ADR 0040: spoken interruption on (off by default)
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain.final_reply = ["faq.hours", "voice.menu"]
        await o.on_asr({"type": "final", "text": "when do you open"})
        await _until(lambda: o.current is not None and o._speaking_since is not None)
        await asyncio.sleep(0.25)  # past the (test) grace of 150 ms, still speaking
        await o.on_asr({"type": "speech_start"})
        assert not o.playing and {"type": "stop"} in client.events
        ev = [c for c in brain.calls if c[:2] == ("event", "barge_in")]
        assert ev and ev[-1][2]["cancelled"] >= 1 and "grace_kept" not in ev[-1][2]
        await o.on_asr({"type": "final", "text": "I want to book an appointment"})
        assert ("final", "I want to book an appointment") in brain.calls  # a normal turn

    _call(run, audio=_audio(grace_ms=150))


def test_v6_barge_profile_kept_for_the_echo_tail_then_normal() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("2")  # Urdu
        await _until(lambda: not o.playing)
        t_end = time.perf_counter()
        assert o.asr_ctl[-1]["mode"] == "barge"  # our audio is still coming back
        await _until(lambda: o.asr_ctl[-1]["mode"] == "normal")
        assert time.perf_counter() - t_end >= 0.25
        assert o.asr_ctl[-1]["threshold"] == audio_config.DEFAULTS["ur"].vad.threshold
        # we speak again before the tail ends: the barge profile simply stays
        o.say([vb.Utterance("m1", "voice.menu", "ur", "x", 1, "s")])
        await _until(lambda: o.asr_ctl[-1]["mode"] == "barge")
        await _until(lambda: not o.playing)
        assert o.asr_ctl[-1]["mode"] == "barge"
        await _until(lambda: o.asr_ctl[-1]["mode"] == "normal")

    _call(run, audio=_audio(grace_ms=0, tail_ms=300), chunks=3, chunk_s=0.01, reprompt_s=5.0)


def test_v6_protected_message_still_never_cut() -> None:
    async def run(o, brain, speaker, client):  # noqa: ANN001, ANN202
        await o.on_key("1")
        await _until(lambda: not o.playing)
        brain.emergency_on = "chest pain"
        await o.on_asr({"type": "partial", "text": "chest pain"})
        await _until(lambda: o.current is not None)
        await asyncio.sleep(0.2)  # past the grace: still protected
        await o.on_asr({"type": "speech_start"})
        assert o.current is not None and o.current.template_key == "safety.emergency_advice"
        await _until(lambda: not o.playing)
        assert "safety.emergency_advice" in speaker.finished
        assert o.state is State.TRANSFERRED

    _call(run, audio=_audio(grace_ms=100))


# -- V-7: the call stays in its language ---------------------------------------------------------
def test_v7_chat_keeps_per_message_language_voice_keeps_the_call_language() -> None:
    import uuid

    conv = Conversation(uuid.uuid4(), "r", "ur", None, "ai", "voice")
    chat = ChatEngine.__new__(ChatEngine)
    chat.conv = dataclasses.replace(conv, channel="chat")
    voice = VoiceBrain.__new__(VoiceBrain)
    voice.conv = conv
    for text in ("Can I move my appointment to next week?", "are you listening"):
        assert chat._turn_language(text) == "en"  # chat: each message's own language
        assert voice._turn_language(text) == "ur"  # call: the chosen language
    voice.conv = dataclasses.replace(conv, language="en")
    for text in ("مجھے اپائنٹمنٹ چاہیے", "mujhe appointment chahiye", "ji haan theek hai"):
        assert voice._turn_language(text) == "en"


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _langs(turn) -> set[str]:  # noqa: ANN001
    return {u.language for u in turn.utterances}


def _call_brain(conn, language: str) -> VoiceBrain:  # noqa: ANN001
    # As clinic-voice does: every call is created in English; consent picks the language.
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models(intent=FakeIntent("other")))
    b.consent(True, "key", language)
    return b


def test_v7_urdu_call_english_utterance_reply_stays_urdu_then_english_please(conn) -> None:  # noqa: ANN001
    b = _call_brain(conn, "ur")
    assert b.conv.language == "ur"  # consent key 2 sets the call's language
    turn = b.final("Can I move my appointment to next week?")
    assert turn.utterances and _langs(turn) == {"ur"}
    turn = b.final("are you listening")
    assert turn.utterances and _langs(turn) == {"ur"}
    # explicit request: "English please" (closed list) switches
    assert {u.language for u in b.switch_language("en")} == {"en"}
    turn = b.final("mujhe appointment chahiye")  # Roman Urdu now stays English
    assert turn.utterances and _langs(turn) == {"en"}


def test_v7_english_call_urdu_utterance_reply_stays_english_then_key_8(conn) -> None:  # noqa: ANN001
    b = _call_brain(conn, "en")
    for text in ("مجھے اپائنٹمنٹ چاہیے", "ji haan theek hai bilkul"):
        turn = b.final(text)
        assert turn.utterances and _langs(turn) == {"en"}, text
    turn = b.final("8")  # key 8: the other language
    assert turn.action == "language:ur" and _langs(turn) == {"ur"}
    turn = b.final("I need to see a doctor about my appointment")
    assert turn.utterances and _langs(turn) == {"ur"}
    turn = b.final("8")  # and back
    assert turn.action == "language:en" and _langs(turn) == {"en"}
    assert _langs(b.final("مجھے اپائنٹمنٹ چاہیے")) == {"en"}


def test_v7_orchestrator_both_brains_follow_consent_and_the_spoken_switch() -> None:
    class LangBrain(Brain):
        def __init__(self) -> None:
            super().__init__()
            self.langs: list[str] = []

        def set_language(self, language):  # noqa: ANN001, ANN201
            self.langs.append(language)

        def switch_language(self, language):  # noqa: ANN001, ANN201
            self._log("switch_language", language)
            return [vb.Utterance("s", "voice.menu", language, "x", 1, "s")]

    async def main():  # noqa: ANN202
        brain, rules = LangBrain(), LangBrain()
        o = CallOrchestrator(brain, FakeSpeaker(chunks=2, chunk_s=0.01), FakeClient(),
                             rules_brain=rules, **FAST)  # fmt: skip
        await o.start()
        o._disclosure_heard = True
        try:
            await o.on_key("2")  # Urdu at consent
            assert o.language == "ur" and rules.langs == ["ur"]
            await o.on_asr({"type": "final", "text": "Can I move my appointment to next week?"})
            assert o.language == "ur"  # one English utterance changes nothing
            await o.on_asr({"type": "final", "text": "English please"})
            assert ("switch_language", "en") in brain.calls
            assert o.language == "en" and rules.langs[-1] == "en"
            await o.on_asr({"type": "final", "text": "مجھے اپائنٹمنٹ چاہیے"})
            assert o.language == "en"
            await o.on_asr({"type": "final", "text": "Urdu mein baat karein"})
            assert o.language == "ur" and rules.langs[-1] == "ur"
        finally:
            await o.end()

    asyncio.run(main())
