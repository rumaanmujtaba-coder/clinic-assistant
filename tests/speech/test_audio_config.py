"""Per-language VAD / barge-in / unclear-audio settings (owner items 3-4, ADR 0030 §3-4): the
endpointer's energy gate, maximum turn length and mid-stream reconfiguration; the config file
override (refused when wrong); the "[unclear audio]" checks; clinic-asr's control-message and
energy helpers. Pure Python: no torch, audio, GPU or model."""

from __future__ import annotations

import json
import math
import struct

import pytest

from services.voice import audio_config
from services.voice.audio_config import QualityLimits, suspect_reasons
from services.voice.vad import FRAME_S, Endpointer, rms_dbfs


def _run(ep: Endpointer, frames: list[tuple[float, float | None]]) -> list:
    return [e for p, db in frames if (e := ep.push(p, db))]


# -- endpointer -----------------------------------------------------------------------------------
def test_energy_gate_quiet_frames_never_open_a_turn() -> None:
    ep = Endpointer(min_speech_ms=250, min_rms_dbfs=-45.0)
    # Silero is confident (background speech), but it is far away: -55 dBFS
    assert _run(ep, [(0.95, -55.0)] * 50) == []
    ev = _run(ep, [(0.95, -30.0)] * 20 + [(0.0, -70.0)] * 20)
    assert [e.kind for e in ev] == ["speech_start", "end_of_turn"]


def test_no_energy_value_means_no_gate() -> None:
    ep = Endpointer(min_speech_ms=96, min_rms_dbfs=-45.0)
    assert [e.kind for e in _run(ep, [(0.9, None)] * 5)] == ["speech_start"]


def test_turn_that_never_ends_is_closed_at_max_speech() -> None:
    ep = Endpointer(min_speech_ms=96, max_speech_ms=3000)
    ev = _run(ep, [(0.9, -30.0)] * 200)  # 6.4 s of steady "speech" (noise above threshold)
    kinds = [e.kind for e in ev]
    assert kinds[:2] == ["speech_start", "end_of_turn"]
    assert 2.9 <= ev[1].audio_s - ev[0].audio_s <= 3.2


def test_configure_mid_stream_stricter_barge_profile() -> None:
    ep = Endpointer(min_speech_ms=96, threshold=0.5)
    b = audio_config.DEFAULTS["en"].barge
    ep.configure(**{k: v for k, v in b.params().items()})
    # ordinary-level echo of our own prompt (prob 0.7, -40 dBFS) does not open a turn
    assert _run(ep, [(0.7, -40.0)] * 40) == []
    # clear speech into the phone does, after the barge minimum (400 ms)
    ev = _run(ep, [(0.95, -25.0)] * 20)
    assert ev and ev[0].kind == "speech_start"
    assert len([1 for _ in range(13)]) * FRAME_S >= 0.4


def test_urdu_profile_is_stricter_than_english() -> None:
    en, ur = audio_config.DEFAULTS["en"], audio_config.DEFAULTS["ur"]
    assert ur.vad.threshold > en.vad.threshold
    assert ur.vad.min_speech_ms > en.vad.min_speech_ms
    assert ur.vad.min_rms_dbfs > en.vad.min_rms_dbfs
    assert ur.quality.no_speech_prob_max < en.quality.no_speech_prob_max
    # U-3 (owner call test 2026-12-24, ADR 0038 §9): callers were cut off at 400 ms
    assert en.vad.silence_ms == 800 and ur.vad.silence_ms == 900
    assert en.digits_silence_ms == 1200 and ur.digits_silence_ms == 1300
    # Urdu noise that English would accept is refused
    noise = [(0.55, -42.0)] * 30
    assert _run(Endpointer(**{k: v for k, v in ur.vad.params().items()}), noise) == []
    assert _run(Endpointer(**{k: v for k, v in en.vad.params().items()}), noise)


def test_rms_dbfs() -> None:
    assert rms_dbfs(b"\0\0" * 512) == -120.0
    full = struct.pack("<512h", *([32767, -32767] * 256))
    assert abs(rms_dbfs(full)) < 0.01
    tenth = struct.pack("<512h", *([3277, -3277] * 256))
    assert abs(rms_dbfs(tenth) - 20 * math.log10(0.1)) < 0.1


# -- config file override -------------------------------------------------------------------------
def test_defaults_are_valid_and_load_without_a_file(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.delenv("CLINIC_VOICE_AUDIO_CONFIG", raising=False)
    assert audio_config.load() == audio_config.DEFAULTS


def test_override_file_per_language(tmp_path) -> None:  # noqa: ANN001
    f = tmp_path / "audio.json"
    f.write_text(json.dumps({"ur": {"vad": {"threshold": 0.65, "min_speech_ms": 350},
                                    "quality": {"no_speech_prob_max": 0.45}}}))  # fmt: skip
    cfg = audio_config.load(str(f))
    assert cfg["ur"].vad.threshold == 0.65 and cfg["ur"].vad.min_speech_ms == 350
    assert cfg["ur"].quality.no_speech_prob_max == 0.45
    assert cfg["en"] == audio_config.DEFAULTS["en"]


@pytest.mark.parametrize("bad", [
    {"fr": {}},
    {"en": {"vad": {"treshold": 0.5}}},
    {"en": {"vad": {"threshold": 1.5}}},
    {"en": {"vad": {"threshold": "high"}}},
    {"en": {"quality": {"compression_max": 9}}},
    {"ur": {"barge": {"min_rms_dbfs": 0}}},
])  # fmt: skip
def test_bad_override_is_refused(tmp_path, bad) -> None:  # noqa: ANN001
    f = tmp_path / "audio.json"
    f.write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        audio_config.load(str(f))


# -- "[unclear audio]" ----------------------------------------------------------------------------
Q = QualityLimits()


@pytest.mark.parametrize(("ev", "reason"), [
    ({"text": ""}, "empty"),
    ({"text": "x", "suspect": True}, "asr_flag"),
    ({"text": "x", "compression_ratio": 3.1}, "repetitive"),
    ({"text": "It's a very good thing.", "no_speech_prob": 0.7, "avg_logprob": -1.2}, "no_speech"),
    ({"text": "x", "avg_logprob": -1.8}, "low_confidence"),
    ({"text": "x", "duration_s": 0.12}, "too_short"),
    ({"text": "x", "rms_dbfs": -58.0}, "too_quiet"),
])  # fmt: skip
def test_unclear_reasons(ev, reason) -> None:  # noqa: ANN001
    assert reason in suspect_reasons(ev, Q)


def test_clear_speech_and_missing_signals_are_not_unclear() -> None:
    good = {"text": "I need an appointment", "no_speech_prob": 0.02, "avg_logprob": -0.25,
            "compression_ratio": 1.1, "duration_s": 1.4, "rms_dbfs": -26.0}  # fmt: skip
    assert suspect_reasons(good, Q) == ()
    known = frozenset({"hello", "yes"})  # the call's closed answers (orchestrator._known)
    assert suspect_reasons({"text": "hello"}, Q, known) == ()  # older clinic-asr: no signals
    # high no-speech alone is not enough when the decoding is confident (Whisper's own rule)
    assert suspect_reasons({"text": "yes", "no_speech_prob": 0.8, "avg_logprob": -0.2}, Q,
                           known) == ()  # fmt: skip


# -- clinic-asr helpers ---------------------------------------------------------------------------
def test_asr_control_message_and_utterance_energy() -> None:
    pytest.importorskip("fastapi")
    from services.speech.asr_server import utterance_dbfs, vad_kwargs

    msg = {"type": "vad", "mode": "barge", **audio_config.DEFAULTS["ur"].barge.params(),
           "evil": "x"}  # fmt: skip
    kw = vad_kwargs(msg)
    assert set(kw) == {"threshold", "min_speech_ms", "silence_ms", "min_rms_dbfs", "max_speech_ms",
                       "onset_gap_ms"}  # fmt: skip
    Endpointer().configure(**kw)  # accepted by the endpointer as is
    assert utterance_dbfs([]) is None
    assert utterance_dbfs([-80.0, -80.0, -30.0, -20.0]) == -25.0
