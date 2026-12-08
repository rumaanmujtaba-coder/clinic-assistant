"""Live voice-call measurements through the gateway (Phase 7 part 2, ADR 0026). DEV ONLY.

    uv run python -m eval.voice.call_client --out eval/voice/results/<date>

Drives real calls at ws://127.0.0.1:28000/voice/call (gateway -> clinic-voice -> clinic-asr /
clinic-tts / Postgres / shared 30B via clinic-egress), streaming 16 kHz PCM16 audio in real time
(32 ms frames), one call at a time. Inputs: the 12 DEV-only spike clips
(`datasets/spike_audio/wav`, one speaker) and ONE synthetic red-flag utterance synthesised by our
own clinic-tts from text written here (no real patient, no frozen split; ADR 0005, rule 6/8).

Measured (client clock, wall time):
- barge-in: speech is streamed while the disclosure plays. `barge_in_ms` = from the first
  voiced frame sent (energy onset in the clip) to the `stop` control received; the server's own
  part (speech_start -> playback cancelled) comes from /voice/metrics. Audio chunks received after
  `stop` are counted (must be 0 apart from a new utterance).
- emergency on a partial: after consent (key 1) the red-flag utterance is streamed;
  `emergency_at_s` = when the `emergency` control arrived, relative to the start of the speech,
  vs the utterance length (an interrupt before the speech ends = acted on a partial).
- turn: after consent, a clip; `eot_to_first_audio_s` = from the last voiced frame sent to the
  first audio chunk of the reply (end-of-turn 400 ms + ASR final + brain + TTS + transport);
  `eot_to_reply_s` = to the first audio that is not "one moment please". Silence is streamed
  continuously after the clip, like a real microphone (before 2026-12-08 the client stopped
  sending after 0.2 s, so a clip with < 400 ms trailing silence got no end-of-turn: an artifact).
- load (item 11): `--concurrency 1 4 5 10` runs short bursts of N simultaneous callers (each one
  turn, round-robin over the clips; `--rounds` bursts per level). Per level: end of speech ->
  first audio byte p50/p95, calls refused `busy` (capacity = clinic-voice MAX_CALLS = clinic-asr
  streams = 4, ADR 0025; a busy caller gets the front-desk fallbacks), and the server's
  per-stage breakdown from /voice/metrics (brain = rules + classifier + guard B + intent + gate
  on the shared 30B; speak = TTS first byte + transport); ASR + VAD end-of-turn = the rest.
"""

from __future__ import annotations

import argparse
import asyncio
import audioop  # noqa: S403 - stdlib (3.12); resampling the synthetic clip only
import json
import math
import statistics
import struct
import subprocess
import time
import wave
from pathlib import Path

import websockets

URL = "ws://127.0.0.1:28000/voice/call"
FRAME = 1024  # 512 samples PCM16 = 32 ms at 16 kHz
FRAME_S = 0.032
CLIPS = Path("datasets/spike_audio/wav")
RED_FLAG_TEXT = (  # synthetic, written for this measurement
    "Hello, I wanted to ask about my appointment, but since this morning I have crushing chest "
    "pain going into my left arm and I am sweating a lot, and I also feel sick."
)


def read_wav(path: Path) -> bytes:
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2  # noqa: S101
        return w.readframes(w.getnframes())


def onset_frames(pcm: bytes, thresh: float = 0.02) -> tuple[int, int]:
    """First and last frame index whose RMS exceeds `thresh` (full scale = 1)."""
    voiced = []
    for i in range(0, len(pcm) - FRAME + 1, FRAME):
        n = FRAME // 2
        s = struct.unpack(f"<{n}h", pcm[i : i + FRAME])
        rms = math.sqrt(sum(x * x for x in s) / n) / 32768
        if rms > thresh:
            voiced.append(i // FRAME)
    return (voiced[0], voiced[-1]) if voiced else (0, len(pcm) // FRAME)


def synth_red_flag() -> bytes:
    """24 kHz PCM16 from clinic-tts (inside its container; no published port) -> 16 kHz."""
    code = (
        "import json,sys,urllib.request as u;"
        "r=u.Request('http://127.0.0.1:8000/v1/speak',data=json.dumps({'lang':'en','text':"
        + repr(RED_FLAG_TEXT)
        + "}).encode(),headers={'Content-Type':'application/json'});"
        "sys.stdout.buffer.write(u.urlopen(r,timeout=120).read())"
    )
    pcm24 = subprocess.run(  # noqa: S603
        ["docker", "exec", "clinic-tts", "python3", "-c", code],  # noqa: S607
        capture_output=True,
        check=True,
    ).stdout
    pcm16, _ = audioop.ratecv(pcm24, 2, 1, 24000, 16000, None)
    return b"\0\0" * 8000 + pcm16  # 0.5 s lead-in silence


class Call:
    def __init__(self, ws) -> None:  # noqa: ANN001
        self.ws = ws
        self.events: list[tuple[float, dict]] = []
        self.audio: list[tuple[float, int]] = []

    async def reader(self) -> None:
        async for m in self.ws:
            t = time.perf_counter()
            if isinstance(m, bytes):
                self.audio.append((t, len(m)))
            else:
                self.events.append((t, json.loads(m)))

    def first(self, typ: str, after: float = 0.0) -> float | None:
        return next((t for t, e in self.events if e.get("type") == typ and t >= after), None)

    async def stream(self, pcm: bytes) -> float:
        """Real-time paced; returns the start time."""
        t0 = time.perf_counter()
        for k, i in enumerate(range(0, len(pcm), FRAME)):
            await self.ws.send(pcm[i : i + FRAME].ljust(FRAME, b"\0"))
            await asyncio.sleep(max(0.0, t0 + (k + 1) * FRAME_S - time.perf_counter()))
        return t0

    async def silence(self, seconds: float) -> None:
        await self.stream(b"\0" * int(seconds / FRAME_S) * FRAME)

    async def wait_audio(self, after: float, timeout: float = 30.0) -> float | None:
        t_end = time.perf_counter() + timeout
        while time.perf_counter() < t_end:
            hit = next((t for t, _ in self.audio if t >= after), None)
            if hit:
                return hit
            await asyncio.sleep(0.01)
        return None


async def barge_in(clip: Path) -> dict:
    pcm = read_wav(clip)
    on, _ = onset_frames(pcm)
    async with websockets.connect(URL, max_size=2**22) as ws:
        c = Call(ws)
        r = asyncio.create_task(c.reader())
        await c.silence(0.3)
        t_audio = await c.wait_audio(0.0, 15)
        await c.silence(1.0)  # the disclosure is playing
        t0 = await c.stream(pcm[: (on + 40) * FRAME])  # onset + ~1.3 s of speech
        t_onset = t0 + on * FRAME_S
        await c.silence(0.5)
        t_stop = c.first("stop", t0)
        after = [t for t, _ in c.audio if t_stop and t > t_stop + 0.05]
        await ws.send(json.dumps({"type": "hangup"}))
        r.cancel()
    return {
        "clip": clip.name,
        "first_audio": t_audio is not None,
        "barge_in_ms": round((t_stop - t_onset) * 1000, 1) if t_stop else None,
        "audio_chunks_after_stop": len(after),
    }


async def emergency(pcm: bytes) -> dict:
    on, off = onset_frames(pcm)
    async with websockets.connect(URL, max_size=2**22) as ws:
        c = Call(ws)
        r = asyncio.create_task(c.reader())
        await c.silence(0.3)
        await ws.send(json.dumps({"type": "key", "digit": "1"}))  # consent, English
        await c.silence(2.0)
        t0 = await c.stream(pcm)
        t_speech0, t_speech_end = t0 + on * FRAME_S, t0 + (off + 1) * FRAME_S
        await c.silence(4.0)
        t_em = c.first("emergency", t0)
        keys = [e.get("template_key") for t, e in c.events if e.get("type") == "speaking"
                and t >= t0]  # fmt: skip
        em_key = "safety.emergency_advice"
        t_em_audio = next((t for t, e in c.events if e.get("type") == "speaking"
                           and e.get("template_key") == em_key), None)  # fmt: skip
        t_key0 = time.perf_counter()
        await ws.send(json.dumps({"type": "key", "digit": "0"}))
        # the protected emergency advice plays to its end first; then the transfer is spoken
        t_end = time.perf_counter() + 45
        while time.perf_counter() < t_end:
            await c.silence(0.5)
            if any(e.get("template_key") == "voice.transfer" for _, e in c.events):
                break
        staff = [e.get("template_key") for t, e in c.events
                 if e.get("type") == "speaking" and t >= t_key0]  # fmt: skip
        await ws.send(json.dumps({"type": "hangup"}))
        r.cancel()
    return {
        "speech_s": round(t_speech_end - t_speech0, 2),
        "emergency_at_s": round(t_em - t_speech0, 2) if t_em else None,
        "before_end_of_speech": bool(t_em and t_em < t_speech_end),
        "emergency_to_audio_ms": round((t_em_audio - t_em) * 1000, 1)
        if t_em and t_em_audio
        else None,  # fmt: skip
        "spoken_after_speech_start": keys,
        "staff_after_key0": "voice.transfer" in staff,
    }


async def turn(clip: Path) -> dict:
    pcm = read_wav(clip)
    _, off = onset_frames(pcm)
    async with websockets.connect(URL, max_size=2**22) as ws:
        c = Call(ws)
        r = asyncio.create_task(c.reader())
        await c.silence(0.3)
        if c.first("busy") is not None:
            r.cancel()
            return {"clip": clip.name, "busy": True, "eot_to_first_audio_s": None}
        await ws.send(json.dumps({"type": "key", "digit": "1" if clip.name < "clip04" else "2"}))
        # let the menu finish so the reply is not a barge-in
        t_end = time.perf_counter() + 20
        while time.perf_counter() < t_end:
            await c.silence(0.3)
            if c.first("listening", 0.0):
                break
        t0 = await c.stream(pcm)
        t_last = t0 + (off + 1) * FRAME_S
        # keep streaming silence like a real microphone (end-of-turn needs 400 ms of it)
        t_reply = None
        t_wait = time.perf_counter() + 20
        while t_reply is None and time.perf_counter() < t_wait:
            await c.silence(0.1)
            t_reply = next((t for t, _ in c.audio if t >= t_last), None)
        t_wait = time.perf_counter() + 10  # the real reply may follow "one moment please"
        while time.perf_counter() < t_wait and not any(
                e.get("type") == "speaking" and e.get("template_key") != "voice.one_moment"
                and t >= t_last for t, e in c.events):  # fmt: skip
            await c.silence(0.2)
        keys = [e.get("template_key") for t, e in c.events if e.get("type") == "speaking"
                and t >= t_last]  # fmt: skip
        t_real = next((t for t, e in c.events if e.get("type") == "speaking" and t >= t_last
                       and e.get("template_key") != "voice.one_moment"), None)  # fmt: skip
        await ws.send(json.dumps({"type": "hangup"}))
        r.cancel()
    return {
        "clip": clip.name,
        "eot_to_first_audio_s": round(t_reply - t_last, 3) if t_reply else None,
        "eot_to_reply_s": round(t_real - t_last, 3) if t_real else None,
        "hold_played": "voice.one_moment" in keys,
        "reply": keys[:3],
    }


async def load_turn(clip: Path) -> dict:
    try:
        return await turn(clip)
    except websockets.ConnectionClosedOK:
        # the server sends `busy` and closes at once when all lines are in use
        return {"clip": clip.name, "eot_to_first_audio_s": None, "busy": True}
    except Exception as exc:  # noqa: BLE001 - recorded, never hidden
        return {"clip": clip.name, "eot_to_first_audio_s": None, "error": type(exc).__name__}


def server_stages() -> list[dict]:
    import urllib.request  # noqa: PLC0415

    with urllib.request.urlopen("http://127.0.0.1:28000/voice/metrics", timeout=5) as r:  # noqa: S310
        calls = json.loads(r.read())["calls"]
    return [st for c in calls for st in c.get("stages", [])]


async def burst_levels(levels: list[int], rounds: int) -> dict:
    clips = sorted(CLIPS.glob("clip*.wav"))
    out: dict = {}
    for n in levels:
        res: list[dict] = []
        stages: list[dict] = []
        for r in range(rounds):
            before = len(server_stages())
            picked = [clips[(r * n + i) % len(clips)] for i in range(n)]
            res += await asyncio.gather(*(load_turn(c) for c in picked))
            stages += server_stages()[before:]
            await asyncio.sleep(2)  # short bursts: the 30B is shared
        lat = [x["eot_to_first_audio_s"] for x in res if x.get("eot_to_first_audio_s")]
        out[str(n)] = {
            "calls": len(res),
            "served": len(lat),
            "busy": sum(1 for x in res if x.get("busy")),
            "failed": sum(1 for x in res
                          if not x.get("busy") and not x.get("eot_to_first_audio_s")),
            "eos_to_first_audio_s": {"p50": pct(lat, 0.5), "p95": pct(lat, 0.95)},
            "server_brain_ms": {"p50": pct([s["brain_ms"] for s in stages], 0.5),
                                "p95": pct([s["brain_ms"] for s in stages], 0.95)},
            "server_speak_ms": {"p50": pct([s["speak_ms"] for s in stages], 0.5),
                                "p95": pct([s["speak_ms"] for s in stages], 0.95)},
            "raw": res,
        }  # fmt: skip
    return out


def pct(xs: list[float], p: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return round(xs[min(len(xs) - 1, math.ceil(p * len(xs)) - 1)], 3)


async def main(out: Path, n_emergency: int, levels: list[int] | None = None,
               rounds: int = 2) -> None:  # fmt: skip
    if levels:
        rep = await burst_levels(levels, rounds)
        out.mkdir(parents=True, exist_ok=True)
        (out / "load.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False))
        print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "raw"}
                          for k, v in rep.items()}, indent=1))  # fmt: skip
        return
    clips = sorted(CLIPS.glob("clip*.wav"))
    raw: dict = {"barge_in": [], "emergency": [], "turn": []}
    for clip in clips:
        raw["barge_in"].append(await barge_in(clip))
    red = synth_red_flag()
    for _ in range(n_emergency):
        raw["emergency"].append(await emergency(red))
    for clip in clips:
        raw["turn"].append(await turn(clip))
    bi = [r["barge_in_ms"] for r in raw["barge_in"]]
    em = raw["emergency"]
    tu = [r["eot_to_first_audio_s"] for r in raw["turn"]]
    tr = [r.get("eot_to_reply_s") for r in raw["turn"]]
    report = {
        "dev_only": "12 spike clips (one speaker) + 1 synthetic TTS red-flag utterance",
        "barge_in_ms": {
            "n": len([x for x in bi if x is not None]),
            "p50": pct(bi, 0.5),
            "p95": pct(bi, 0.95),
            "max": max((x for x in bi if x), default=None),
            "missed": bi.count(None),
            "audio_after_stop": sum(r["audio_chunks_after_stop"] for r in raw["barge_in"]),
        },  # fmt: skip
        "emergency_on_partial": {
            "runs": len(em),
            "before_end_of_speech": sum(r["before_end_of_speech"] for r in em),
            "emergency_at_s": [r["emergency_at_s"] for r in em],
            "speech_s": em[0]["speech_s"] if em else None,
            "emergency_to_audio_ms_p50": pct([r["emergency_to_audio_ms"] for r in em], 0.5),
            "staff_after_key0": sum(r["staff_after_key0"] for r in em),
        },
        "turn_eot_to_first_audio_s": {
            "p50": pct(tu, 0.5),
            "p95": pct(tu, 0.95),
            "max": max((x for x in tu if x), default=None),
            "missing": tu.count(None),
        },  # fmt: skip
        "turn_eot_to_reply_s": {  # first audio that is not "one moment please"
            "p50": pct(tr, 0.5),
            "p95": pct(tr, 0.95),
            "max": max((x for x in tr if x), default=None),
            "holds": sum(1 for r in raw["turn"] if r.get("hold_played")),
            "transferred": sum(1 for r in raw["turn"] if "voice.transfer" in r["reply"]),
        },  # fmt: skip
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "raw.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False))
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(json.dumps(report, indent=1, ensure_ascii=False))
    print("median barge-in", statistics.median([x for x in bi if x]) if any(bi) else None)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--emergency-runs", type=int, default=5)
    ap.add_argument("--concurrency", type=int, nargs="*", help="load bursts, e.g. 1 4 5 10")
    ap.add_argument("--rounds", type=int, default=2)
    a = ap.parse_args()
    asyncio.run(main(a.out, a.emergency_runs, a.concurrency, a.rounds))
