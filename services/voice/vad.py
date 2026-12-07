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
    ) -> None:
        if not 0 < threshold < 1:
            raise ValueError("threshold must be in (0, 1)")
        self.silence_frames = max(1, round(silence_ms / 1000 / FRAME_S))
        self.min_speech_frames = max(1, round(min_speech_ms / 1000 / FRAME_S))
        self.on, self.off = threshold, threshold - 0.15
        self.frames = 0
        self.in_speech = False
        self.voiced = 0
        self.silent = 0
        self.last_voiced_end = 0.0

    @property
    def now_s(self) -> float:
        return self.frames * FRAME_S

    def push(self, prob: float) -> VadEvent | None:
        self.frames += 1
        if not self.in_speech:
            self.voiced = self.voiced + 1 if prob >= self.on else 0
            if self.voiced >= self.min_speech_frames:
                self.in_speech, self.silent = True, 0
                self.last_voiced_end = self.now_s
                return VadEvent("speech_start", self.now_s - self.voiced * FRAME_S)
            return None
        if prob >= self.off:
            self.silent = 0
            self.last_voiced_end = self.now_s
            return None
        self.silent += 1
        if self.silent >= self.silence_frames:
            self.in_speech, self.voiced, self.silent = False, 0, 0
            return VadEvent("end_of_turn", self.now_s, speech_end_s=self.last_voiced_end)
        return None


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
