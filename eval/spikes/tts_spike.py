"""TTS spike: Kokoro-82M (runs INSIDE clinic-spike:0.1 via run_gpu_job.sh). DEV ONLY.

Questions: which languages/voices Kokoro supports; can it speak intelligible Urdu; which input
script it needs; time-to-first-audio.

Urdu has no Kokoro voice, so we try the Hindi voices (spoken Hindi and Urdu are close) with four
inputs for each Urdu template sentence:
  A  devanagari      Hindi pipeline, the sentence transliterated to Devanagari
  B  urdu_espeak_ur  Urdu script -> espeak-ng Urdu phonemes (misaki EspeakG2P 'ur') -> Hindi voice
  C  roman_urdu      Hindi pipeline, Roman Urdu (Latin script) text
  D  urdu_script     Hindi pipeline, Urdu script text as-is
Intelligibility PROXY (not a listening test): transcribe each sample with whisper-large-v3-turbo
(forced Urdu) and score against the Urdu-script reference with the script-insensitive WER from
score_asr.py. Samples are saved for a human listening check.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from huggingface_hub import snapshot_download

sys.path.insert(0, "/spikes")
import score_asr  # noqa: E402

RESULTS = Path("/spikes/results")
SAMPLES = RESULTS / "tts_samples"
KOKORO = ("hexgrad/Kokoro-82M", "f3ff3571791e39611d31c381e3a41a3af07b4987")
TURBO = ("openai/whisper-large-v3-turbo", "41f01f3fe87f28c78e2fbf8b568835947dd65ed9")

URDU = [
    {
        "id": "ur1",
        "urdu": "آپ کی اپائنٹمنٹ جمعرات شام پانچ بجے کے لیے کنفرم ہو گئی ہے۔",
        "devanagari": "आपकी अपॉइंटमेंट जुमेरात शाम पाँच बजे के लिए कन्फ़र्म हो गई है।",
        "roman": "Aap ki appointment Jumeraat shaam paanch baje ke liye confirm ho gayi hai.",
    },
    {
        "id": "ur2",
        "urdu": "کلینک پیر سے ہفتہ صبح نو بجے سے رات آٹھ بجے تک کھلا ہے۔",
        "devanagari": "क्लिनिक पीर से हफ़्ता सुबह नौ बजे से रात आठ बजे तक खुला है।",
        "roman": "Clinic peer se hafta subah nau baje se raat aath baje tak khula hai.",
    },
    {
        "id": "ur3",
        "urdu": "براہ کرم انتظار کریں، میں آپ کو کلینک کے عملے سے ملا رہا ہوں۔",
        "devanagari": "बराए करम इंतज़ार करें, मैं आपको क्लिनिक के अमले से मिला रहा हूँ।",
        "roman": "Baraye karam intezaar karein, main aap ko clinic ke amlay se mila raha hoon.",
    },
]
ENGLISH = [
    {"id": "en1", "text": "Your appointment is confirmed for Thursday at five PM."},
    {"id": "en2", "text": "Please hold, I am connecting you to a member of our clinic staff."},
]


def set_cap() -> None:
    cap = float(os.environ.get("SPIKE_CAP_GIB", "3"))
    total = torch.cuda.mem_get_info()[1]
    torch.cuda.set_per_process_memory_fraction(min(1.0, cap * 2**30 / total))


def synth(gen) -> tuple[np.ndarray, float, float, str]:
    """Consume a Kokoro generator; return audio, time-to-first-audio, total time, phonemes."""
    t0 = time.perf_counter()
    first = None
    chunks, phonemes = [], []
    for result in gen:
        audio = result.audio if hasattr(result, "audio") else result[2]
        ps = result.phonemes if hasattr(result, "phonemes") else result[1]
        if audio is None:
            continue
        if first is None:
            torch.cuda.synchronize()
            first = time.perf_counter() - t0
        chunks.append(audio.detach().cpu().numpy() if torch.is_tensor(audio) else np.asarray(audio))
        phonemes.append(ps or "")
    total = time.perf_counter() - t0
    if not chunks:
        return np.zeros(0, dtype=np.float32), float("nan"), total, ""
    return np.concatenate(chunks), first, total, " | ".join(phonemes)


def main() -> None:
    from kokoro import KModel, KPipeline
    from kokoro import pipeline as kp
    from misaki import espeak

    set_cap()
    SAMPLES.mkdir(parents=True, exist_ok=True)
    kdir = snapshot_download(KOKORO[0], revision=KOKORO[1], local_files_only=True)
    voices = sorted(p.stem for p in Path(kdir, "voices").glob("*.pt"))
    t0 = time.perf_counter()
    model = KModel(repo_id=KOKORO[0]).to("cuda").eval()
    load_s = time.perf_counter() - t0
    pipe_en = KPipeline(lang_code="a", repo_id=KOKORO[0], model=model)
    pipe_hi = KPipeline(lang_code="h", repo_id=KOKORO[0], model=model)
    g2p_ur = espeak.EspeakG2P(language="ur")
    synth(pipe_en("Warm up.", voice="af_heart"))  # warm-up

    samples = []

    def save(sample_id: str, variant: str, voice: str, text: str, gen, ref: str | None) -> None:
        audio, ttfa, total, ps = synth(gen)
        dur = len(audio) / 24000
        path = SAMPLES / f"{sample_id}_{variant}_{voice}.wav"
        if len(audio):
            sf.write(path, audio, 24000, subtype="PCM_16")
        samples.append(
            {
                "id": sample_id,
                "variant": variant,
                "voice": voice,
                "input": text,
                "reference": ref,
                "phonemes": ps,
                "audio_s": round(dur, 2),
                "ttfa_s": round(ttfa, 3),
                "synth_s": round(total, 3),
                "rtf": round(total / dur, 3) if dur else None,
                "file": path.name if len(audio) else None,
            }
        )
        print(sample_id, variant, voice, f"ttfa={ttfa:.3f}s audio={dur:.1f}s", ps[:80], flush=True)

    for s in ENGLISH:
        save(
            s["id"],
            "english",
            "af_heart",
            s["text"],
            pipe_en(s["text"], voice="af_heart"),
            s["text"],
        )
    for s in URDU:
        for voice in ("hf_alpha", "hm_omega"):
            save(
                s["id"],
                "A_devanagari",
                voice,
                s["devanagari"],
                pipe_hi(s["devanagari"], voice=voice),
                s["urdu"],
            )
            ps, _ = g2p_ur(s["urdu"])
            gen = (
                pipe_hi.generate_from_tokens(ps, voice=voice)
                if hasattr(pipe_hi, "generate_from_tokens")
                else iter(())
            )
            save(s["id"], "B_urdu_espeak_ur", voice, ps, gen, s["urdu"])
            save(
                s["id"],
                "C_roman_urdu",
                voice,
                s["roman"],
                pipe_hi(s["roman"], voice=voice),
                s["urdu"],
            )
            save(
                s["id"],
                "D_urdu_script",
                voice,
                s["urdu"],
                pipe_hi(s["urdu"], voice=voice),
                s["urdu"],
            )

    # Intelligibility proxy: whisper-turbo round trip (forced Urdu for Urdu samples).
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    wdir = snapshot_download(TURBO[0], revision=TURBO[1], local_files_only=True)
    proc = WhisperProcessor.from_pretrained(wdir)
    asr = (
        WhisperForConditionalGeneration.from_pretrained(wdir, dtype=torch.float16).to("cuda").eval()
    )
    for s in samples:
        if not s["file"]:
            s["roundtrip"] = None
            continue
        audio, sr = sf.read(SAMPLES / s["file"], dtype="float32")
        idx = np.round(np.arange(0, len(audio), sr / 16000)).astype(int)
        audio16 = audio[idx[idx < len(audio)]]
        feats = proc(audio16, sampling_rate=16000, return_tensors="pt").input_features.to(
            "cuda", torch.float16
        )
        lang = "en" if s["variant"] == "english" else "ur"
        with torch.inference_mode():
            ids = asr.generate(feats, language=lang, task="transcribe", max_new_tokens=128)
        text = proc.batch_decode(ids, skip_special_tokens=True)[0].strip()
        sc = score_asr.score_clip(s["reference"], text)
        s["roundtrip"] = {"text": text, "wer": sc["wer"], "si_wer": sc["si_wer"]}
        print("roundtrip", s["id"], s["variant"], s["voice"], sc["si_wer"], text, flush=True)

    by_variant: dict[str, list[float]] = {}
    for s in samples:
        if s["roundtrip"]:
            by_variant.setdefault(s["variant"], []).append(s["roundtrip"]["si_wer"])
    result = {
        "note": "DEV ONLY. Round-trip WER is an intelligibility PROXY, not a listening test.",
        "kokoro_revision": KOKORO[1],
        "lang_codes": getattr(kp, "LANG_CODES", None),
        "voices": voices,
        "urdu_voice_available": any(v.startswith("u") for v in voices),
        "model_load_s": round(load_s, 2),
        "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "roundtrip_si_wer_mean_by_variant": {
            k: round(sum(v) / len(v), 3) for k, v in sorted(by_variant.items())
        },
        "samples": samples,
    }
    (RESULTS / "tts_kokoro.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    print(json.dumps(result["roundtrip_si_wer_mean_by_variant"]))
    print("wrote", RESULTS / "tts_kokoro.json")


if __name__ == "__main__":
    main()
