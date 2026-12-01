"""Turn-detection spike: Silero VAD + smart-turn-v2 (runs INSIDE clinic-spike:0.1). DEV ONLY.

Each clip gets 2 s of near-silence appended, simulating the caller stopping and waiting.
  * true end of speech = last speech segment end (offline Silero, full clip)
  * streaming Silero VADIterator (32 ms frames): when does the 'end' event fire, for
    min_silence 200 / 500 / 800 ms -> end-of-speech delay = event time - true end
  * smart-turn-v2 at the 200 ms VAD event: P(turn complete) and inference latency (GPU and CPU);
    strategy "VAD 200 ms + smart-turn" = 200 ms event + inference, falling back to the 800 ms
    VAD event when smart-turn says "incomplete"
  * mid-utterance check: smart-turn on each clip cut at 55 % of its speech (should be
    "incomplete") - indicative only
"""

from __future__ import annotations

import json
import os
import statistics
import time
import wave
from pathlib import Path

import numpy as np
import torch
from huggingface_hub import snapshot_download
from safetensors.torch import load_file
from silero_vad import VADIterator, get_speech_timestamps, load_silero_vad
from torch import nn
from transformers import Wav2Vec2Config, Wav2Vec2FeatureExtractor, Wav2Vec2Model

AUDIO = Path("/audio/wav")
RESULTS = Path("/spikes/results")
SMART_TURN = ("pipecat-ai/smart-turn-v2", "3267e96b50db03fe030b9869eb35f849a5eea1fa")
SR = 16000
FRAME = 512  # 32 ms at 16 kHz (Silero requirement)


class SmartTurnV2(nn.Module):
    """Wav2Vec2 encoder + attention pooling + MLP head (layout from the published weights)."""

    def __init__(self, config: Wav2Vec2Config) -> None:
        super().__init__()
        h = config.hidden_size
        self.wav2vec2 = Wav2Vec2Model(config)
        self.pool_attention = nn.Sequential(nn.Linear(h, 256), nn.Tanh(), nn.Linear(256, 1))
        self.classifier = nn.Sequential(
            nn.Linear(h, 256),
            nn.LayerNorm(256),
            nn.GELU(),
            nn.Dropout(0.1),
            nn.Linear(256, 64),
            nn.GELU(),
            nn.Linear(64, 1),
        )

    def forward(self, input_values: torch.Tensor) -> torch.Tensor:
        hidden = self.wav2vec2(input_values).last_hidden_state
        weights = torch.softmax(self.pool_attention(hidden), dim=1)
        pooled = (hidden * weights).sum(dim=1)
        return torch.sigmoid(self.classifier(pooled)).squeeze(-1)


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        return (
            np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        )


def main() -> None:
    cap = float(os.environ.get("SPIKE_CAP_GIB", "2"))
    torch.cuda.set_per_process_memory_fraction(min(1.0, cap * 2**30 / torch.cuda.mem_get_info()[1]))
    rng = np.random.default_rng(0)
    vad = load_silero_vad()
    sdir = snapshot_download(SMART_TURN[0], revision=SMART_TURN[1], local_files_only=True)
    config = Wav2Vec2Config.from_pretrained(sdir)
    st = SmartTurnV2(config)
    missing, unexpected = st.load_state_dict(load_file(f"{sdir}/model.safetensors"), strict=False)
    st.eval()
    fe = Wav2Vec2FeatureExtractor.from_pretrained(sdir)
    st_gpu = SmartTurnV2(config)
    st_gpu.load_state_dict(st.state_dict())
    st_gpu = st_gpu.to("cuda").eval()

    def smart_turn(audio: np.ndarray, device: str) -> tuple[float, float]:
        audio = audio[-8 * SR :]
        x = torch.tensor(fe(audio, sampling_rate=SR, return_tensors="np").input_values)
        model = st_gpu if device == "cuda" else st
        if device == "cuda":
            torch.cuda.synchronize()
        t = time.perf_counter()
        with torch.inference_mode():
            p = float(model(x.to(device))[0])
        if device == "cuda":
            torch.cuda.synchronize()
        return p, time.perf_counter() - t

    clip0 = load_wav(sorted(AUDIO.glob("clip*.wav"))[0])
    smart_turn(clip0, "cuda"), smart_turn(clip0, "cpu")  # warm-up
    rows = []
    for path in sorted(AUDIO.glob("clip*.wav")):
        speech = load_wav(path)
        audio = np.concatenate([speech, rng.normal(0, 1e-4, 2 * SR).astype(np.float32)])
        segs = get_speech_timestamps(
            torch.tensor(audio), vad, sampling_rate=SR, return_seconds=True
        )
        true_end = segs[-1]["end"] if segs else len(speech) / SR
        row = {"clip": path.stem, "true_end_s": round(true_end, 3), "vad_end_event_delay_s": {}}
        event_200 = None
        for min_sil in (200, 500, 800):
            it = VADIterator(vad, threshold=0.5, sampling_rate=SR, min_silence_duration_ms=min_sil)
            last_end_event = None
            vad_ms = []
            for i in range(0, len(audio) - FRAME + 1, FRAME):
                t = time.perf_counter()
                ev = it(torch.tensor(audio[i : i + FRAME]))
                vad_ms.append((time.perf_counter() - t) * 1000)
                if ev and "end" in ev:
                    last_end_event = (i + FRAME) / SR
            delay = None if last_end_event is None else round(last_end_event - true_end, 3)
            row["vad_end_event_delay_s"][str(min_sil)] = delay
            row.setdefault("vad_frame_ms_p50", round(statistics.median(vad_ms), 3))
            if min_sil == 200:
                event_200 = last_end_event
        if event_200 is not None:
            p_gpu, lat_gpu = smart_turn(audio[: int(event_200 * SR)], "cuda")
            p_cpu, lat_cpu = smart_turn(audio[: int(event_200 * SR)], "cpu")
            complete = p_gpu >= 0.5
            fallback = row["vad_end_event_delay_s"]["800"]
            row["smart_turn"] = {
                "p_complete": round(p_gpu, 3),
                "p_complete_cpu": round(p_cpu, 3),
                "latency_gpu_s": round(lat_gpu, 4),
                "latency_cpu_s": round(lat_cpu, 4),
                "strategy_delay_s": round(
                    (row["vad_end_event_delay_s"]["200"] + lat_gpu) if complete else fallback, 3
                ),
            }
        cut = speech[: int(0.55 * true_end * SR)]
        p_mid, _ = smart_turn(cut, "cuda")
        row["mid_utterance_p_complete"] = round(p_mid, 3)
        rows.append(row)
        print(json.dumps(row), flush=True)

    def stat(values: list[float]) -> dict:
        v = sorted(x for x in values if x is not None)
        return (
            {"p50": round(statistics.median(v), 3), "max": round(max(v), 3), "n": len(v)}
            if v
            else {}
        )

    with_st = [r for r in rows if "smart_turn" in r]
    summary = {
        "vad_only_delay_s": {
            k: stat([r["vad_end_event_delay_s"][k] for r in rows]) for k in ("200", "500", "800")
        },
        "vad200_plus_smart_turn_delay_s": stat(
            [r["smart_turn"]["strategy_delay_s"] for r in with_st]
        ),
        "smart_turn_latency_gpu_s": stat([r["smart_turn"]["latency_gpu_s"] for r in with_st]),
        "smart_turn_latency_cpu_s": stat([r["smart_turn"]["latency_cpu_s"] for r in with_st]),
        "smart_turn_complete_at_end": (
            f"{sum(r['smart_turn']['p_complete'] >= 0.5 for r in with_st)}/{len(with_st)}"
        ),
        "smart_turn_incomplete_mid_utterance": (
            f"{sum(r['mid_utterance_p_complete'] < 0.5 for r in rows)}/{len(rows)}"
        ),
        "silero_frame_ms_p50": round(statistics.median(r["vad_frame_ms_p50"] for r in rows), 3),
        "smart_turn_load": {
            "missing_keys": list(missing)[:5],
            "unexpected_keys": list(unexpected)[:5],
        },
    }
    out = {
        "note": "DEV-ONLY single-speaker clips; indicative only (ADR 0005)",
        "summary": summary,
        "rows": rows,
    }
    (RESULTS / "turn_detection.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(summary))
    print("wrote", RESULTS / "turn_detection.json")


if __name__ == "__main__":
    main()
