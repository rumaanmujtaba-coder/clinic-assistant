"""Phase 7 part 1 speech measurements (ADR 0025). DEV ONLY: spike clips, synthetic text.

Runs in a throwaway container on clinic-internal (the services publish no port), see
eval/speech/README.md. Writes raw timings + hypotheses; scoring is eval/speech/score.py (host).
  ASR batch:   POST /v1/transcribe per clip, 3 runs (latency, RTF)
  ASR stream:  WS /v1/stream per clip at real-time pace (32 ms frames) + 1.2 s trailing silence:
               speech_start, partials, final (end-of-turn and final latency)
  TTS:         time to first audio byte: cached template (/v1/template) vs dynamic slot (/v1/speak)
"""

from __future__ import annotations

import asyncio
import http.client
import json
import statistics
import sys
import time
import wave
from pathlib import Path

import websockets

ASR, TTS = "clinic-asr", "clinic-tts"
FRAME = 512 * 2  # bytes of PCM16 per 32 ms frame


def post(host: str, path: str, body: bytes, ctype: str) -> tuple[float, float, bytes, int]:
    """-> (time to first body byte, total time, body, status)."""
    c = http.client.HTTPConnection(host, 8000, timeout=120)
    t0 = time.perf_counter()
    c.request("POST", path, body=body, headers={"Content-Type": ctype})
    r = c.getresponse()
    first = r.read(1)
    ttfb = time.perf_counter() - t0
    rest = r.read()
    total = time.perf_counter() - t0
    c.close()
    return ttfb, total, first + rest, r.status


def pcm(path: Path) -> bytes:
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1  # noqa: S101
        return w.readframes(w.getnframes())


async def stream_clip(audio: bytes, silence_ms: int) -> dict:
    events = []
    audio = audio + b"\x00\x00" * int(16000 * 1.2)
    async with websockets.connect(f"ws://{ASR}:8000/v1/stream?silence_ms={silence_ms}") as ws:
        t0 = time.perf_counter()

        async def reader() -> None:
            async for msg in ws:
                ev = json.loads(msg)
                ev["wall_s"] = round(time.perf_counter() - t0, 4)
                events.append(ev)

        task = asyncio.create_task(reader())
        for i in range(0, len(audio), FRAME):
            await ws.send(audio[i : i + FRAME])
            target = t0 + (i // FRAME + 1) * 0.032
            await asyncio.sleep(max(0.0, target - time.perf_counter()))
        await ws.send("end")
        try:
            await asyncio.wait_for(task, timeout=10)
        except TimeoutError:
            task.cancel()
    return {"events": events}


def main() -> None:
    wav_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
    clips = sorted(wav_dir.glob("clip*.wav"))
    res: dict = {"note": "DEV-ONLY single-speaker spike clips (ADR 0005); indicative only"}
    batch = []
    for clip in clips:
        body = clip.read_bytes()
        runs = []
        for _ in range(3):
            _, total, data, status = post(ASR, "/v1/transcribe", body, "audio/wav")
            runs.append({"status": status, "wall_s": round(total, 4), **json.loads(data)})
        batch.append({"clip": clip.stem, "runs": runs})
        print("batch", clip.stem, runs[0]["latency_s"], runs[0]["text"][:60], flush=True)
    res["batch"] = batch
    stream = []
    for clip in clips:
        r = asyncio.run(stream_clip(pcm(clip), 400))
        r["clip"] = clip.stem
        stream.append(r)
        fin = [e for e in r["events"] if e["type"] == "final"]
        print("stream", clip.stem, len(r["events"]), fin[-1]["final_latency_s"] if fin else None,
              flush=True)  # fmt: skip
    res["stream"] = stream
    # TTS: cached template vs dynamic slot (time to first audio byte), 20 runs each.
    tts_cases = {
        "cached_template_en": ("/v1/template", {"lang": "en"}),
        "cached_template_ur": ("/v1/template", {"lang": "ur"}),
        "dynamic_slot_en_date": ("/v1/speak", {"lang": "en", "text": "Thursday 10 December 2026"}),
        "dynamic_slot_en_time": ("/v1/speak", {"lang": "en", "text": "five thirty PM"}),
        "dynamic_slot_ur_date": ("/v1/speak", {"lang": "ur", "text": "जुमेरात 10 दिसंबर 2026"}),
        "dynamic_slot_ur_name": ("/v1/speak", {"lang": "ur", "text": "डॉक्टर अहमद"}),
        "full_sentence_en_runtime": ("/v1/speak", {"lang": "en", "text":
            "Please hold, I am connecting you to a member of our clinic staff."}),
    }  # fmt: skip
    tmpl = json.loads(Path(sys.argv[3]).read_text()) if len(sys.argv) > 3 else None
    tts = {}
    for name, (path, body) in tts_cases.items():
        if path == "/v1/template":
            if not tmpl:
                continue
            lang = body["lang"]
            body = {k: tmpl[k] for k in ("key", "version", "content_sha256")}
            body |= {"lang": lang, "slots": tmpl["slots"][lang]}
        data = json.dumps(body, ensure_ascii=False).encode()
        ttfa, totals, status = [], [], None
        for _ in range(20):
            first, total, audio, status = post(TTS, path, data, "application/json")
            ttfa.append(first)
            totals.append(total)
        tts[name] = {
            "status": status,
            "ttfa_p50_s": round(statistics.median(ttfa), 4),
            "ttfa_p95_s": round(sorted(ttfa)[18], 4),
            "total_p50_s": round(statistics.median(totals), 4),
            "audio_s": round(len(audio) / 2 / 24000, 2),
        }
        print("tts", name, tts[name], flush=True)
    res["tts"] = tts
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
