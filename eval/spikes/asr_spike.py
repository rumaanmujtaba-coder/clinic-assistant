"""ASR spike (runs INSIDE clinic-spike:0.1 via run_gpu_job.sh). DEV ONLY - Phase 0 Step 0.4.

Models (revisions pinned as in deploy/models/manifest.yaml):
  turbo          openai/whisper-large-v3-turbo                 cap 3 GiB (ADR 0002 ASR slot)
  turbo_urdu     turbo + awaaz-se-alfaaz/whisper-turbo-v3-urdu  cap 3 GiB (LoRA merged)
  large_v3       openai/whisper-large-v3                       cap 5 GiB (on-demand batch slot)
Configs: language auto-detect, and forced Urdu ("ur").
Writes /spikes/results/asr_raw.json (hypotheses, latency, real-time factor, peak memory).
Scoring happens on the host: eval/spikes/score_asr.py.
"""

from __future__ import annotations

import json
import os
import time
import wave
from pathlib import Path

import numpy as np
import torch
from huggingface_hub import snapshot_download
from transformers import WhisperForConditionalGeneration, WhisperProcessor

AUDIO = Path("/audio/wav")
RESULTS = Path("/spikes/results")
TURBO = ("openai/whisper-large-v3-turbo", "41f01f3fe87f28c78e2fbf8b568835947dd65ed9")
ADAPTER = ("awaaz-se-alfaaz/whisper-turbo-v3-urdu", "cecf53b6a99bb96230e9afaa17c99f802c735a88")
LARGE = ("openai/whisper-large-v3", "06f233fe06e710322aca913c1bc4249a0d71fce1")
CAPS_GIB = {"turbo": 3.0, "turbo_urdu": 3.0, "large_v3": 5.0}


def local(repo_rev: tuple[str, str]) -> str:
    return snapshot_download(repo_rev[0], revision=repo_rev[1], local_files_only=True)


def set_cap(cap_gib: float) -> None:
    total = torch.cuda.mem_get_info()[1]
    torch.cuda.set_per_process_memory_fraction(min(1.0, cap_gib * 2**30 / total))


def load_wav(path: Path) -> tuple[np.ndarray, float]:
    with wave.open(str(path)) as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1:
            raise ValueError(f"{path}: expected 16 kHz mono")
        frames = w.readframes(w.getnframes())
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, len(audio) / 16000


def merge_lora(model: WhisperForConditionalGeneration, adapter_dir: str) -> dict:
    """Merge a PEFT LoRA adapter into the base weights: W += (B @ A) * scale."""
    from safetensors.torch import load_file

    cfg = json.loads(Path(adapter_dir, "adapter_config.json").read_text())
    r, alpha = cfg["r"], cfg["lora_alpha"]
    scale = alpha / (r**0.5) if cfg.get("use_rslora") else alpha / r
    weights = load_file(str(Path(adapter_dir, "adapter_model.safetensors")))
    params = dict(model.named_parameters())
    merged, unmatched = 0, []
    for key, a in weights.items():
        if ".lora_A." not in key:
            if ".lora_B." not in key:
                unmatched.append(key)
            continue
        b = weights[key.replace(".lora_A.", ".lora_B.")]
        target = key.removeprefix("base_model.model.").replace(".lora_A.weight", ".weight")
        if target not in params:
            unmatched.append(key)
            continue
        with torch.no_grad():
            p = params[target]
            p += (b.float() @ a.float()).mul(scale).to(p.dtype).to(p.device)
        merged += 1
    return {
        "r": r,
        "lora_alpha": alpha,
        "scale": scale,
        "target_modules": cfg.get("target_modules"),
        "merged_matrices": merged,
        "unmatched_keys": unmatched[:10],
        "base_model": cfg.get("base_model_name_or_path"),
    }


def run_model(
    name: str,
    model_dir: str,
    processor: WhisperProcessor,
    clips: list[Path],
    adapter_dir: str | None = None,
) -> dict:
    set_cap(CAPS_GIB[name])
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    t0 = time.perf_counter()
    model = WhisperForConditionalGeneration.from_pretrained(model_dir, dtype=torch.float16).to(
        "cuda"
    )
    info: dict = {}
    if adapter_dir:
        info["adapter"] = merge_lora(model, adapter_dir)
    model.eval()
    load_s = time.perf_counter() - t0
    out = {"model": name, "cap_gib": CAPS_GIB[name], "load_s": round(load_s, 2), **info, "runs": []}

    prompt = os.environ.get("ASR_PROMPT")
    prompt_ids = (
        processor.get_prompt_ids(prompt, return_tensors="pt").to("cuda") if prompt else None
    )

    def transcribe(
        audio: np.ndarray, language: str | None, use_prompt: bool = False
    ) -> tuple[str, float, str | None]:
        feats = processor(audio, sampling_rate=16000, return_tensors="pt").input_features
        feats = feats.to("cuda", torch.float16)
        torch.cuda.synchronize()
        t = time.perf_counter()
        detected = None
        with torch.inference_mode():
            if language is None:
                try:
                    lang_ids = model.detect_language(feats)
                    detected = processor.tokenizer.decode(lang_ids[0]).strip("<|>")
                except Exception as exc:  # noqa: BLE001 - optional API, record and continue
                    detected = f"n/a ({type(exc).__name__})"
            kwargs = {"prompt_ids": prompt_ids} if use_prompt and prompt_ids is not None else {}
            ids = model.generate(
                feats, language=language, task="transcribe", max_new_tokens=160, **kwargs
            )
        torch.cuda.synchronize()
        latency = time.perf_counter() - t
        text = processor.batch_decode(ids, skip_special_tokens=True)[0].strip()
        if use_prompt and prompt and text.startswith(prompt.strip()):
            text = text[len(prompt.strip()) :].strip()
        return text, latency, detected

    transcribe(load_wav(clips[0])[0], None)  # warm-up
    configs = [("auto", None, False), ("forced_ur", "ur", False)]
    if prompt:
        configs.append(("auto_prompt", None, True))
    for config, lang, use_prompt in configs:
        for clip in clips:
            audio, dur = load_wav(clip)
            text, latency, detected = transcribe(audio, lang, use_prompt)
            run = {
                "clip": clip.stem,
                "config": config,
                "text": text,
                "detected_language": detected,
                "latency_s": round(latency, 3),
                "duration_s": round(dur, 2),
                "rtf": round(latency / dur, 3),
            }
            out["runs"].append(run)
            print(name, config, clip.stem, f"{latency:.2f}s", detected, text, flush=True)
    out["peak_alloc_gib"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
    model = None  # release before the next model loads
    torch.cuda.empty_cache()
    return out


def main() -> None:
    clips = sorted(AUDIO.glob("clip*.wav"))
    turbo_dir, large_dir, adapter_dir = local(TURBO), local(LARGE), local(ADAPTER)
    results = {
        "dataset_note": "DEV-ONLY single-speaker spike clips; indicative only (ADR 0005)",
        "adapter_generation_config": json.loads(
            Path(adapter_dir, "generation_config.json").read_text()
        ),
        "adapter_training_config": json.loads(
            Path(adapter_dir, "training_config.json").read_text()
        ),
        "gpu": torch.cuda.get_device_name(0),
        "cap_env_gib": os.environ.get("SPIKE_CAP_GIB"),
        "asr_prompt": os.environ.get("ASR_PROMPT"),
        "models": [],
    }
    results["models"].append(
        run_model("turbo", turbo_dir, WhisperProcessor.from_pretrained(turbo_dir), clips)
    )
    results["models"].append(
        run_model(
            "turbo_urdu", turbo_dir, WhisperProcessor.from_pretrained(turbo_dir), clips, adapter_dir
        )
    )
    results["models"].append(
        run_model("large_v3", large_dir, WhisperProcessor.from_pretrained(large_dir), clips)
    )
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "asr_raw.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print("wrote", RESULTS / "asr_raw.json")


if __name__ == "__main__":
    main()
