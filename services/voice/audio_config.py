"""Per-language voice audio settings: VAD, the barge-in profile and the "unclear audio" checks
(owner items 3-4, 2026-12-22; ADR 0030).

Pure Python (no torch, no model): clinic-voice decides per call which profile clinic-asr's
endpointer uses (`normal` while the caller has the floor, `barge` while the assistant or a staff
reply is speaking), and whether a final transcript is SUSPECT ("[unclear audio]": never acted
on, the rules still run, shown greyed out to staff).

Defaults are starting points chosen from published defaults and our one DEV measurement, NOT
from a noise study (there is no recorded noise set yet; owner manual testing is the evidence).
Why each value, in short (the full reasoning is in ADR 0030 §3):

- `threshold` (Silero speech probability to open a turn): Silero's own default is 0.5 (English
  stays there). Urdu 0.6: the owner heard background noise open turns in Urdu mode, and the Urdu
  adapter then turns that noise into plausible-looking Urdu text that passes the compression
  check, so the cost of a false turn is higher in Urdu; a higher bar trades a little sensitivity
  to quiet speech for fewer false turns.
- `min_speech_ms` (voiced time before a turn opens): ADR 0025 used 200 ms; Silero's own default
  `min_speech_duration_ms` is 250. English 250, Urdu 300 (short noise bursts: door, cough,
  keyboard rarely last 300 ms of continuous "speech").
- `silence_ms` (end of turn): 400 ms for both, the measured setting (ADR 0004, latency budget
  stage 1). No evidence yet that Urdu needs longer; raising it costs latency on every turn.
- `min_rms_dbfs` (frame energy floor; quieter frames never count as speech): far-field office
  speech and fan noise sit around -55 to -45 dBFS in a browser after noise suppression and AGC,
  close talk around -30 to -20 dBFS. English -50, Urdu -45.
- `max_speech_ms`: a turn that never ends (steady noise held above the threshold) is closed at
  20 s, so the call can never wait forever on a turn that is not speech.
- Barge-in profile (while we speak): threshold 0.8, 400 ms, -35 dBFS for both languages; echo of
  our own audio and room speech must not cut a prompt, a caller talking into the phone still can.
- Whisper confidence (`QualityLimits`): Whisper's own decoding defaults are no-speech
  probability > 0.6 together with average log-probability < -1.0 ("silence"), and compression
  ratio > 2.4 ("repetitive"); we keep those, add a floor of -1.5 for average log-probability on
  its own (clearly garbled), a minimum duration and a minimum energy for the whole utterance.
  Urdu: no-speech 0.5 (stricter, same reason as the VAD threshold).

Override without a code change: `CLINIC_VOICE_AUDIO_CONFIG` = path of a JSON file such as
`{"ur": {"vad": {"threshold": 0.65}, "quality": {"no_speech_prob_max": 0.45}}}`. Unknown keys or
out-of-range values are refused at start (fail loudly, never silently ignored).
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, replace
from typing import Any

LANGUAGES = ("en", "ur")


@dataclass(frozen=True)
class VadProfile:
    threshold: float  # Silero speech probability to open a turn (hysteresis: -0.15 to stay)
    min_speech_ms: int  # voiced time before a turn opens
    silence_ms: int  # silence that ends a turn
    min_rms_dbfs: float  # frames quieter than this never count as speech
    max_speech_ms: int = 20_000  # a turn longer than this is closed (steady noise never hangs)

    def check(self) -> None:
        if not 0.05 <= self.threshold <= 0.95:
            raise ValueError("vad.threshold must be in [0.05, 0.95]")
        if not 32 <= self.min_speech_ms <= 2000:
            raise ValueError("vad.min_speech_ms must be in [32, 2000]")
        if not 100 <= self.silence_ms <= 3000:
            raise ValueError("vad.silence_ms must be in [100, 3000]")
        if not -90.0 <= self.min_rms_dbfs <= -10.0:
            raise ValueError("vad.min_rms_dbfs must be in [-90, -10]")
        if not 3000 <= self.max_speech_ms <= 60_000:
            raise ValueError("vad.max_speech_ms must be in [3000, 60000]")

    def params(self) -> dict[str, Any]:
        """What clinic-asr's `{"type": "vad", ...}` control message carries."""
        return asdict(self)


@dataclass(frozen=True)
class QualityLimits:
    no_speech_prob_max: float = 0.6  # with avg_logprob < no_speech_logprob: "no speech"
    no_speech_logprob: float = -1.0
    avg_logprob_min: float = -1.5  # alone: clearly garbled
    compression_max: float = 2.4  # Whisper's repetition heuristic (ADR 0025 §2)
    min_duration_s: float = 0.25
    min_rms_dbfs: float = -50.0

    def check(self) -> None:
        if not 0.05 <= self.no_speech_prob_max <= 0.99:
            raise ValueError("quality.no_speech_prob_max must be in [0.05, 0.99]")
        if not -5.0 <= self.avg_logprob_min <= 0.0 or not -5.0 <= self.no_speech_logprob <= 0.0:
            raise ValueError("quality log-probability limits must be in [-5, 0]")
        if not 1.0 <= self.compression_max <= 5.0:
            raise ValueError("quality.compression_max must be in [1, 5]")
        if not 0.0 <= self.min_duration_s <= 2.0:
            raise ValueError("quality.min_duration_s must be in [0, 2]")
        if not -90.0 <= self.min_rms_dbfs <= -10.0:
            raise ValueError("quality.min_rms_dbfs must be in [-90, -10]")


@dataclass(frozen=True)
class LanguageAudio:
    vad: VadProfile
    barge: VadProfile
    quality: QualityLimits = field(default_factory=QualityLimits)


_BARGE = VadProfile(threshold=0.8, min_speech_ms=400, silence_ms=400, min_rms_dbfs=-35.0)
DEFAULTS: dict[str, LanguageAudio] = {
    "en": LanguageAudio(
        vad=VadProfile(threshold=0.5, min_speech_ms=250, silence_ms=400, min_rms_dbfs=-50.0),
        barge=_BARGE,
        quality=QualityLimits(min_duration_s=0.25, min_rms_dbfs=-50.0),
    ),
    "ur": LanguageAudio(
        vad=VadProfile(threshold=0.6, min_speech_ms=300, silence_ms=400, min_rms_dbfs=-45.0),
        barge=_BARGE,
        quality=QualityLimits(no_speech_prob_max=0.5, min_duration_s=0.3, min_rms_dbfs=-45.0),
    ),
}


def _merge(base: Any, over: dict, where: str) -> Any:  # noqa: ANN401 - dataclass instance
    if not isinstance(over, dict):
        raise ValueError(f"{where}: expected an object")
    names = set(base.__dataclass_fields__)
    unknown = set(over) - names
    if unknown:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)}")
    kw = {}
    for k, v in over.items():
        cur = getattr(base, k)
        if isinstance(cur, (VadProfile, QualityLimits)):
            kw[k] = _merge(cur, v, f"{where}.{k}")
        elif isinstance(cur, bool) or not isinstance(v, (int, float)) or isinstance(v, bool):
            raise ValueError(f"{where}.{k}: expected a number")
        else:
            kw[k] = type(cur)(v)
    return replace(base, **kw)


def load(path: str | None = None) -> dict[str, LanguageAudio]:
    """Defaults, overridden by the JSON file at `path` (or CLINIC_VOICE_AUDIO_CONFIG)."""
    path = path if path is not None else os.environ.get("CLINIC_VOICE_AUDIO_CONFIG") or None
    cfg = dict(DEFAULTS)
    if path:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or set(data) - set(LANGUAGES):
            raise ValueError(f"audio config: top-level keys must be among {LANGUAGES}")
        for lang, over in data.items():
            cfg[lang] = _merge(cfg[lang], over, lang)
    for la in cfg.values():
        la.vad.check()
        la.barge.check()
        la.quality.check()
    return cfg


def suspect_reasons(ev: dict, q: QualityLimits) -> tuple[str, ...]:
    """Why a final transcript is "[unclear audio]" (empty = clear). Signals missing from the
    event (an older clinic-asr) are not counted; clinic-asr's own `suspect` flag always is."""
    out: list[str] = []
    text = (ev.get("text") or "").strip()
    if not text:
        out.append("empty")
    if ev.get("suspect"):
        out.append("asr_flag")
    cr = ev.get("compression_ratio")
    if isinstance(cr, (int, float)) and cr > q.compression_max:
        out.append("repetitive")
    nsp, alp = ev.get("no_speech_prob"), ev.get("avg_logprob")
    if isinstance(nsp, (int, float)) and isinstance(alp, (int, float)):
        if nsp > q.no_speech_prob_max and alp < q.no_speech_logprob:
            out.append("no_speech")
    if isinstance(alp, (int, float)) and alp < q.avg_logprob_min:
        out.append("low_confidence")
    dur = ev.get("duration_s")
    if isinstance(dur, (int, float)) and dur < q.min_duration_s:
        out.append("too_short")
    rms = ev.get("rms_dbfs")
    if isinstance(rms, (int, float)) and rms < q.min_rms_dbfs:
        out.append("too_quiet")
    return tuple(dict.fromkeys(out))
