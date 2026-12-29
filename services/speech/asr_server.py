"""clinic-asr: whisper-large-v3-turbo + awaaz Urdu LoRA (merged), auto language (ADR 0004, 0025).

Runs inside clinic-asr (image clinic-asr:0.1), started by deploy/vllm/entrypoint.sh after the
preflight. Internal network only; no published port (H11-C1).

Endpoints
- GET  /health                 model ids, revisions, cap, GPU stats, in-flight streams
- POST /v1/transcribe          body: 16 kHz mono PCM16 WAV -> {text, language, latency_s}
- WS   /v1/stream?silence_ms=  binary PCM16 16 kHz frames in; JSON events out:
    speech_start, partial {text, audio_s}, final {text, language, speech_end_s, eot_s,
    final_latency_s}. Text "end" flushes and closes.

Streaming: Silero VAD (services.voice.vad) per 32 ms frame. While the caller speaks, the
utterance so far is decoded every --partial-every-s (partial transcripts: the red-flag rules run
on every partial, ADR 0004). When silence starts, a speculative final is decoded on the audio up
to the last voiced frame; if no speech resumes before end-of-turn it IS the final (nothing left
to decode at end-of-turn). Whisper is not incremental, so each decode re-reads the utterance.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import re
import threading
import time
import wave
import zlib
from collections import deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse

from services.speech import runtime
from services.voice.vad import FRAME_SAMPLES, SAMPLE_RATE, Endpointer, rms_dbfs

_LANG_TOKEN = re.compile(r"<\|([a-z]{2,3})\|>")
PREROLL_FRAMES = 10  # 320 ms of audio kept before speech start
# V-6 (2026-12-23): a strict profile reports speech_start only after `min_speech_ms` (barge-in:
# 600-700 ms) of sustained speech; the frames of that onset are kept too, so the transcript of a
# real barge-in starts at the caller's first word (2.56 s covers any allowed `min_speech_ms`,
# max 2000 ms, plus tolerated gaps and the lead).
ONSET_KEEP_FRAMES = 80
SPECULATE_AFTER_FRAMES = 4  # start the speculative final after 128 ms of silence
TAIL_S = 0.2  # audio kept after the last voiced frame in a final
MIN_SPEECH_MS = 200  # shorter voiced bursts (clicks, breaths) do not open a turn
# Whisper's own hallucination heuristic: highly repetitive output compresses well. A final above
# this is flagged `suspect` (kept, never dropped: the caller decides; ADR 0025 §2).
MAX_COMPRESSION_RATIO = 2.4
_ARABIC = re.compile(r"[\u0600-\u06ff]")
_LATIN = re.compile(r"[A-Za-z]")
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")


def script_of(text: str) -> str:
    """Output script, decided in code (urdu-script-convention §4.4): Devanagari = ASR failure."""
    found = [n for n, rx in (("urdu", _ARABIC), ("latin", _LATIN), ("devanagari", _DEVANAGARI))
             if rx.search(text)]  # fmt: skip
    return found[0] if len(found) == 1 else ("mixed" if found else "none")


_VAD_KEYS = {"threshold": float, "min_speech_ms": int, "silence_ms": int,
             "min_rms_dbfs": float, "max_speech_ms": int, "onset_gap_ms": int}  # fmt: skip


def onset_frames(now_s: float, speech_start_s: float, kept: int) -> int:
    """How many kept frames (before the current one) start a new utterance: 320 ms as before,
    or, for a longer onset (a strict barge-in profile), the whole onset plus ~96 ms lead."""
    onset = round((now_s - speech_start_s) / FRAME_S_LEN) - 1  # minus the current frame
    return max(0, min(kept, max(PREROLL_FRAMES, onset + 3)))


def vad_kwargs(ctl: dict) -> dict:
    """The allowed endpointer settings of a `vad` control message (others ignored)."""
    return {k: t(ctl[k]) for k, t in _VAD_KEYS.items() if ctl.get(k) is not None}


MAX_PROMPT_CHARS, MAX_PROMPT_TOKENS = 400, 120


def prompt_of(ctl: dict) -> str | None:
    """The text of a `{"type": "prompt"}` control message (ADR 0040 §3): one line, capped; None
    clears it. Used for finals only."""
    text = ctl.get("text")
    if not isinstance(text, str):
        return None
    return " ".join(text.split())[:MAX_PROMPT_CHARS] or None


def utterance_dbfs(frames_db: list[float]) -> float | None:
    """Energy of the voiced part of an utterance: mean dBFS of its louder half of frames."""
    if not frames_db:
        return None
    top = sorted(frames_db)[len(frames_db) // 2 :]
    return round(sum(top) / len(top), 1)


def compression_ratio(text: str) -> float:
    b = text.encode("utf-8")
    return len(b) / len(zlib.compress(b)) if b else 0.0


def merge_lora(model, adapter_dir: str) -> dict:  # noqa: ANN001
    """W += (B @ A) * scale for every LoRA pair (as eval/spikes/asr_spike.py, Step 0.4)."""
    import torch  # noqa: PLC0415
    from safetensors.torch import load_file  # noqa: PLC0415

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
    if unmatched or not merged:
        raise SystemExit(f"REFUSED: LoRA merge incomplete ({merged} merged, {unmatched[:3]})")
    return {"merged_matrices": merged, "r": r, "lora_alpha": alpha}


class Asr:
    def __init__(self, args) -> None:  # noqa: ANN001
        import torch  # noqa: PLC0415
        from transformers import WhisperForConditionalGeneration, WhisperProcessor  # noqa: PLC0415

        self.torch = torch
        base = runtime.pinned_dir(args.model, args.revision)
        adapter = runtime.pinned_dir(args.adapter, args.adapter_revision)
        self.processor = WhisperProcessor.from_pretrained(base)
        model = WhisperForConditionalGeneration.from_pretrained(base, dtype=torch.float16)
        self.model = model.to("cuda").eval()
        self.merge = merge_lora(self.model, adapter)
        self.max_new_tokens = args.max_model_len
        self.lock = threading.Lock()  # one decode at a time on the GPU
        self.ids = {
            "model": args.model,
            "revision": args.revision,
            "adapter": args.adapter,
            "adapter_revision": args.adapter_revision,
        }

    def _prompt_kw(self, prompt: str | None) -> tuple[dict, int]:
        """generate() arguments for a priming prompt and its length in tokens."""
        if not prompt:
            return {}, 0
        ids = self.processor.get_prompt_ids(prompt, return_tensors="pt")[:MAX_PROMPT_TOKENS]
        return {"prompt_ids": ids.to("cuda")}, len(ids)

    def transcribe(self, audio, *, confidence: bool = False, prompt: str | None = None) -> dict:  # noqa: ANN001 - float32 numpy, 16 kHz
        """`confidence=True` (finals only) adds Whisper's own confidence signals: the average
        log-probability of the decoded tokens and the no-speech probability (the `<|nospeech|>`
        token at the start-of-transcript position, as in OpenAI's decoder). Any failure to
        compute them leaves them None (the orchestrator then uses the other checks)."""
        torch = self.torch
        feats = self.processor(audio, sampling_rate=SAMPLE_RATE, return_tensors="pt")
        feats = feats.input_features.to("cuda", torch.float16)
        alp = nsp = None
        prime, n_prompt = self._prompt_kw(prompt if confidence else None)  # finals only
        with self.lock:
            torch.cuda.synchronize()
            t = time.perf_counter()
            with torch.inference_mode():
                if confidence:
                    try:
                        gen = self.model.generate(
                            feats, task="transcribe", max_new_tokens=self.max_new_tokens,
                            return_dict_in_generate=True, output_scores=True, **prime)  # fmt: skip
                        ids = gen.sequences
                        alp = avg_logprob(ids[0].tolist(), gen.scores, torch)
                    except Exception:  # noqa: BLE001 - signals optional; transcript is not
                        n_prompt = 0  # decoded again without the prompt
                        ids = self.model.generate(
                            feats, task="transcribe", max_new_tokens=self.max_new_tokens
                        )
                    nsp = self._no_speech_prob(feats)
                else:
                    ids = self.model.generate(
                        feats, task="transcribe", max_new_tokens=self.max_new_tokens
                    )
            torch.cuda.synchronize()
            latency = time.perf_counter() - t
        raw = self.processor.batch_decode(ids, skip_special_tokens=False)[0]
        langs = _LANG_TOKEN.findall(raw)  # first <|xx|> after <|startoftranscript|> = detected
        lang = langs[0] if langs else None
        text = self.processor.batch_decode(ids, skip_special_tokens=True)[0].strip()
        cr = compression_ratio(text)
        return {
            "text": text,
            "language": lang,
            "script": script_of(text),
            "compression_ratio": round(cr, 2),
            "suspect": cr > MAX_COMPRESSION_RATIO or len(ids[0]) - n_prompt >= self.max_new_tokens,
            "avg_logprob": None if alp is None else round(alp, 3),
            "no_speech_prob": None if nsp is None else round(nsp, 3),
            "latency_s": round(latency, 4),
        }

    def _no_speech_prob(self, feats) -> float | None:  # noqa: ANN001
        try:
            tok = self.processor.tokenizer
            sot = tok.convert_tokens_to_ids("<|startoftranscript|>")
            ns = tok.convert_tokens_to_ids("<|nospeech|>")
            if ns is None or ns == tok.unk_token_id:
                ns = tok.convert_tokens_to_ids("<|nocaptions|>")
            dec = self.torch.tensor([[sot]], device=feats.device)
            logits = self.model(input_features=feats, decoder_input_ids=dec).logits[0, -1]
            return float(logits.float().softmax(-1)[ns].item())
        except Exception:  # noqa: BLE001 - optional signal
            return None


def avg_logprob(seq: list[int], scores, torch) -> float | None:  # noqa: ANN001
    """Mean log-probability of the generated tokens (the last len(scores) ids of `seq`), special
    tokens included as Whisper does. None if nothing was generated."""
    if not scores:
        return None
    gen = seq[-len(scores) :]
    lps = [float(torch.log_softmax(s[0].float(), -1)[t].item())
           for s, t in zip(scores, gen, strict=True)]  # fmt: skip
    lps = [x for x in lps if x > -1e9]  # forced tokens (suppressed elsewhere) carry no signal
    return sum(lps) / len(lps) if lps else None


def pcm16_to_float(buf: bytes):  # noqa: ANN201
    import numpy as np  # noqa: PLC0415

    return np.frombuffer(buf, dtype=np.int16).astype(np.float32) / 32768.0


def wav_to_float(data: bytes):  # noqa: ANN201
    with wave.open(io.BytesIO(data)) as w:
        if w.getframerate() != SAMPLE_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("expected 16 kHz mono PCM16 WAV")
        return pcm16_to_float(w.readframes(w.getnframes()))


def build_app(args):  # noqa: ANN001, ANN201
    import torch  # noqa: PLC0415

    from services.voice.vad import silero_prob_fn  # noqa: PLC0415

    asr = Asr(args)
    asr.transcribe(pcm16_to_float(b"\x00\x00" * SAMPLE_RATE))  # warm-up
    slots = threading.BoundedSemaphore(args.max_num_seqs)
    state = {"in_flight": 0}
    app = FastAPI(title="clinic-asr", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "service": "clinic-asr",
            **asr.ids,
            "lora": asr.merge,
            "gpu_memory_utilization": args.gpu_memory_utilization,
            "max_num_seqs": args.max_num_seqs,
            "in_flight": state["in_flight"],
            "vad": {"library": "silero-vad", "default_silence_ms": args.silence_ms},
            "gpu": runtime.gpu_stats(),
        }

    @app.post("/v1/transcribe")
    async def transcribe(request: Request) -> JSONResponse:
        if not slots.acquire(blocking=False):
            raise HTTPException(503, "busy: max-num-seqs reached")
        state["in_flight"] += 1
        try:
            try:
                audio = wav_to_float(await request.body())
            except (ValueError, wave.Error, EOFError) as exc:
                raise HTTPException(422, str(exc)) from exc
            out = await asyncio.to_thread(asr.transcribe, audio)
            out["duration_s"] = round(len(audio) / SAMPLE_RATE, 3)
            out["rtf"] = round(out["latency_s"] / max(out["duration_s"], 1e-6), 4)
            return JSONResponse(out)
        finally:
            state["in_flight"] -= 1
            slots.release()

    @app.websocket("/v1/stream")
    async def stream(ws: WebSocket) -> None:
        if not slots.acquire(blocking=False):
            await ws.close(code=1013)
            return
        state["in_flight"] += 1
        send_lock = asyncio.Lock()

        async def send(obj: dict) -> None:
            async with send_lock:
                await ws.send_text(json.dumps(obj, ensure_ascii=False))

        try:
            await ws.accept()
            silence_ms = int(ws.query_params.get("silence_ms", args.silence_ms))
            ep = Endpointer(silence_ms=silence_ms, min_speech_ms=MIN_SPEECH_MS)
            energy: list[float] = []  # frame dBFS of the current utterance (final's rms_dbfs)
            prob = silero_prob_fn()
            preroll: deque[bytes] = deque(maxlen=ONSET_KEEP_FRAMES)
            utt = bytearray()
            utt_start_s = 0.0
            pending = b""
            partial_task: asyncio.Task | None = None
            partial_at = 0
            prompt: str | None = None  # ADR 0040 §3: set by clinic-voice only when priming is on
            spec: dict = {}  # speculative final: {"end": speech_end_s, "task": Task}

            async def run_partial(snapshot: bytes, audio_s: float) -> None:
                out = await asyncio.to_thread(asr.transcribe, pcm16_to_float(snapshot))
                await send({"type": "partial", "text": out["text"], "audio_s": audio_s,
                            "decode_s": out["latency_s"]})  # fmt: skip

            def final_audio(speech_end_s: float) -> bytes:
                n = int((speech_end_s - utt_start_s + TAIL_S) * SAMPLE_RATE) * 2
                return bytes(utt[: max(n, 0)])

            async def finish(speech_end_s: float, eot_s: float) -> None:
                t0 = time.perf_counter()
                task = spec.get("task") if spec.get("end") == speech_end_s else None
                out = await task if task else await asyncio.to_thread(
                    lambda: asr.transcribe(pcm16_to_float(final_audio(speech_end_s)),
                                           confidence=True, prompt=prompt))  # fmt: skip
                await send({"type": "final", **out, "speech_end_s": round(speech_end_s, 3),
                            "duration_s": round(max(0.0, speech_end_s - ep.speech_start_s), 3),
                            "rms_dbfs": utterance_dbfs(energy),
                            "eot_s": round(eot_s, 3), "speculative": task is not None,
                            "final_latency_s": round(time.perf_counter() - t0, 4)})  # fmt: skip

            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("text") == "end":
                    if ep.in_speech:
                        await finish(ep.last_voiced_end, ep.now_s)
                    break
                if msg.get("text"):
                    # {"type": "vad", ...}: per-language / barge-in profile (ADR 0030 §3).
                    with contextlib.suppress(ValueError, TypeError):
                        ctl = json.loads(msg["text"])
                        if isinstance(ctl, dict) and ctl.get("type") == "vad":
                            ep.configure(**vad_kwargs(ctl))
                        elif isinstance(ctl, dict) and ctl.get("type") == "prompt":
                            prompt = prompt_of(ctl)
                    continue
                data = pending + (msg.get("bytes") or b"")
                n = len(data) // (FRAME_SAMPLES * 2) * FRAME_SAMPLES * 2
                frames, pending = data[:n], data[n:]
                for i in range(0, n, FRAME_SAMPLES * 2):
                    frame = frames[i : i + FRAME_SAMPLES * 2]
                    p = prob(torch.from_numpy(pcm16_to_float(frame)))
                    db = rms_dbfs(frame)
                    was = ep.in_speech
                    ev = ep.push(p, db)
                    if ev and ev.kind == "speech_start":
                        keep = onset_frames(ep.now_s, ev.audio_s, len(preroll))
                        utt = bytearray(b"".join(list(preroll)[len(preroll) - keep :]))
                        utt_start_s = ep.now_s - FRAME_S_LEN * (keep + 1)
                        utt += frame
                        energy = [db]
                        partial_at, spec = 0, {}
                        await send({"type": "speech_start", "audio_s": round(ev.audio_s, 3)})
                        continue
                    if was:
                        utt += frame
                        energy.append(db)
                    else:
                        preroll.append(frame)
                    if ev and ev.kind == "end_of_turn":
                        await finish(ev.speech_end_s, ev.audio_s)
                        preroll.clear()
                        continue
                    if not ep.in_speech:
                        continue
                    if (
                        ep.silent == SPECULATE_AFTER_FRAMES
                        and spec.get("end") != ep.last_voiced_end
                    ):
                        snap = final_audio(ep.last_voiced_end)
                        spec = {"end": ep.last_voiced_end, "task": asyncio.create_task(
                            asyncio.to_thread(asr.transcribe, pcm16_to_float(snap),
                                              confidence=True, prompt=prompt))}  # fmt: skip
                    elif (
                        ep.silent == 0
                        and len(utt) - partial_at >= args.partial_every_s * SAMPLE_RATE * 2
                        and (partial_task is None or partial_task.done())
                    ):
                        partial_at = len(utt)
                        partial_task = asyncio.create_task(run_partial(bytes(utt), ep.now_s))
            if partial_task and not partial_task.done():
                await partial_task
        finally:
            state["in_flight"] -= 1
            slots.release()
            try:
                await ws.close()
            except RuntimeError:
                pass

    return app


FRAME_S_LEN = FRAME_SAMPLES / SAMPLE_RATE


def main() -> None:
    p = runtime.base_parser("clinic-asr")
    p.add_argument("--model", required=True)
    p.add_argument("--revision", required=True)
    p.add_argument("--adapter", required=True)
    p.add_argument("--adapter-revision", required=True)
    p.add_argument("--silence-ms", type=int, default=400)
    p.add_argument("--partial-every-s", type=float, default=0.6)
    args = p.parse_args()
    runtime.require_offline()
    runtime.apply_gpu_cap(args.gpu_memory_utilization)
    import uvicorn  # noqa: PLC0415

    app = build_app(args)
    runtime.mark_ready()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
