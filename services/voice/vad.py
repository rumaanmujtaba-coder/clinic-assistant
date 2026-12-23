"""End-of-turn detection with Silero VAD (ADR 0004: start at 400 ms silence; ADR 0025).

Silero VAD (pip `silero-vad`, MIT) is used as a LIBRARY: the packaged TorchScript model, on CPU,
no download. The state machine below is pure Python so it can be tested without torch: it takes
one speech probability per 32 ms frame (512 samples at 16 kHz) and reports speech start, speech
end (the last voiced frame) and end-of-turn (`silence_ms` of continuous silence after speech).

Phase 7 part 1: clinic-asr's streaming endpoint runs it in-process (the voice orchestrator that
will own it is Phase 7 part 2).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 512  # Silero v5 frame at 16 kHz
FRAME_S = FRAME_SAMPLES / SAMPLE_RATE  # 0.032 s
DEFAULT_SILENCE_MS = 400  # ADR 0004 starting point; tune per language later (latency-budget.md)


@dataclass(frozen=True)
class VadEvent:
    kind: str  # speech_start | end_of_turn
    audio_s: float  # stream time of the event (end of the frame that triggered it)
    speech_end_s: float | None = None  # end_of_turn: end of the last voiced frame


class Endpointer:
    """Hysteresis on Silero probabilities (threshold / threshold - 0.15, as Silero's own
    VADIterator), plus a minimum speech duration so clicks do not open a turn."""

    def __init__(
        self,
        silence_ms: int = DEFAULT_SILENCE_MS,
        threshold: float = 0.5,
        min_speech_ms: int = 96,
        min_rms_dbfs: float | None = None,
        max_speech_ms: int | None = None,
        onset_gap_ms: int = 0,
    ) -> None:
        self.frames = 0
        self.in_speech = False
        self.voiced = 0
        self.onset = 0  # frames since the current onset began (voiced + tolerated gaps)
        self.gap = 0  # consecutive unvoiced frames inside the current onset
        self.onset_gap_frames = 0
        self.silent = 0
        self.last_voiced_end = 0.0
        self.speech_start_s = 0.0
        self.configure(silence_ms=silence_ms, threshold=threshold, min_speech_ms=min_speech_ms,
                       min_rms_dbfs=min_rms_dbfs, max_speech_ms=max_speech_ms,
                       onset_gap_ms=onset_gap_ms)  # fmt: skip

    def configure(self, *, silence_ms: int | None = None, threshold: float | None = None,
                  min_speech_ms: int | None = None, min_rms_dbfs: float | None = None,
                  max_speech_ms: int | None = None,
                  onset_gap_ms: int | None = None) -> None:  # fmt: skip
        """Change the profile mid-stream (per language; stricter while the assistant speaks:
        ADR 0030 §3). A turn already open keeps going under the new numbers.

        `onset_gap_ms` (V-6, 2026-12-23): unvoiced frames this long or shorter inside an onset
        do not restart the `min_speech_ms` count (they do not count towards it either), so real
        speech with a short dip between syllables still opens a turn under a strict profile,
        while a pause longer than that starts the count again (the speech must be sustained).
        0 = every unvoiced frame restarts the count (the behaviour before V-6)."""
        if onset_gap_ms is not None:
            if not 0 <= onset_gap_ms <= 500:
                raise ValueError("onset_gap_ms must be in [0, 500]")
            self.onset_gap_frames = round(onset_gap_ms / 1000 / FRAME_S)
        if threshold is not None:
            if not 0.15 < threshold < 1:
                raise ValueError("threshold must be in (0.15, 1)")
            self.on, self.off = threshold, threshold - 0.15
        if silence_ms is not None:
            self.silence_frames = max(1, round(silence_ms / 1000 / FRAME_S))
        if min_speech_ms is not None:
            self.min_speech_frames = max(1, round(min_speech_ms / 1000 / FRAME_S))
        self.min_rms_dbfs = min_rms_dbfs  # None = no energy gate
        self.max_speech_frames = (
            None if max_speech_ms is None else max(1, round(max_speech_ms / 1000 / FRAME_S))
        )

    @property
    def now_s(self) -> float:
        return self.frames * FRAME_S

    def push(self, prob: float, rms_dbfs: float | None = None) -> VadEvent | None:
        self.frames += 1
        # Energy gate: a frame quieter than the floor never counts as speech, whatever Silero
        # says (far-field office speech, fans, line noise).
        quiet = (self.min_rms_dbfs is not None and rms_dbfs is not None
                 and rms_dbfs < self.min_rms_dbfs)  # fmt: skip
        if not self.in_speech:
            if prob >= self.on and not quiet:
                self.voiced += 1
                self.onset += 1
                self.gap = 0
            elif self.voiced and self.gap < self.onset_gap_frames:
                self.gap += 1  # a short dip inside the onset: kept, not counted
                self.onset += 1
            else:
                self.voiced = self.onset = self.gap = 0
            if self.voiced >= self.min_speech_frames:
                self.in_speech, self.silent = True, 0
                self.last_voiced_end = self.now_s
                self.speech_start_s = self.now_s - self.onset * FRAME_S
                self.voiced = self.onset = self.gap = 0
                return VadEvent("speech_start", self.speech_start_s)
            return None
        if (
            self.max_speech_frames is not None
            and self.now_s - self.speech_start_s >= self.max_speech_frames * FRAME_S
        ):
            # A "turn" that never ends is steady noise above the threshold: close it, so the
            # call can never wait for ever on it (no dead air, ADR 0030 §2).
            self.in_speech, self.voiced, self.onset, self.gap, self.silent = False, 0, 0, 0, 0
            return VadEvent("end_of_turn", self.now_s, speech_end_s=self.last_voiced_end)
        if prob >= self.off and not quiet:
            self.silent = 0
            self.last_voiced_end = self.now_s
            return None
        self.silent += 1
        if self.silent >= self.silence_frames:
            self.in_speech, self.voiced, self.onset, self.gap, self.silent = False, 0, 0, 0, 0
            return VadEvent("end_of_turn", self.now_s, speech_end_s=self.last_voiced_end)
        return None


def rms_dbfs(pcm16: bytes) -> float:
    """Frame energy in dBFS (PCM16 LE); digital silence = -120."""
    import array  # noqa: PLC0415
    import math  # noqa: PLC0415

    a = array.array("h")
    a.frombytes(pcm16[: len(pcm16) // 2 * 2])
    if not a:
        return -120.0
    ms = sum(x * x for x in a) / len(a)
    return -120.0 if ms <= 0 else max(-120.0, 10 * math.log10(ms / (32768.0**2)))


def silero_prob_fn() -> Callable[[object], float]:
    """Packaged Silero model (TorchScript, CPU). Returns f(frame_tensor[512]) -> probability."""
    import torch  # noqa: PLC0415 - only inside the speech containers
    from silero_vad import load_silero_vad  # noqa: PLC0415

    model = load_silero_vad(onnx=False)
    model.reset_states()

    def prob(frame: object) -> float:
        with torch.inference_mode():
            return float(model(frame, SAMPLE_RATE).item())

    prob.reset = model.reset_states  # type: ignore[attr-defined]
    return prob
