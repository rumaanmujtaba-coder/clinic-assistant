"""clinic-voice: the browser "phone" call service (Phase 7 part 2, ADR 0026).

    uvicorn services.voice.app:app --host 0.0.0.0 --port 8000 --no-access-log

Runs in the backend image on clinic-internal only; the gateway routes same-origin `/voice/`
to it (WebSocket upgrade). It talks only to clinic-postgres, clinic-asr, clinic-tts and, for the
shared 30B, clinic-egress (exactly like the backend). No outbound call anywhere else (rule 5).

WebSocket `/voice/call` (one call):
- browser -> server: binary = PCM16 LE mono 16 kHz microphone frames; text JSON
  `{"type": "key", "digit": "0".."9"}`, `{"type": "digits", "value": "..."}` (screen digit entry
  for an identity step), `{"type": "keypad"}` (the caller chose the keypad menu),
  `{"type": "hangup"}`, `{"type": "stopped", "ms": x}` (the browser's own time to flush its
  playback buffer after a `stop`, for the measurement); browser call only (ADR 0036):
  `{"type": "ptt", "mode": bool}` (push-to-talk on / off; hands-free is the default),
  `{"type": "ptt", "down": bool}` (hold / release: press = barge-in, release = end of turn;
  outside the hold microphone frames are dropped here), `{"type": "text", "value": "..."}` (a
  typed caller turn, same pipeline as a clear spoken final); `{"type": "barge_mode", "speech":
  bool}` (ADR 0040: spoken barge-in for this call; off by default = interruption by key only).
- server -> browser: binary = PCM16 LE mono 24 kHz audio of gate-passed utterances ONLY; text
  JSON control: `state`, `speaking`, `listening`, `stop` (flush playback now), `emergency`,
  `unavailable` (no AI: show the non-AI front-desk paths), `keypad` (keypad menu mode), `busy`,
  `error`.
Nothing is logged except codes and timings (H11-C6); audio is never stored.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from collections.abc import AsyncIterator

import psycopg
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from services.api.log import configure_logging, log_event, log_to_stderr
from services.api.settings import get_settings
from services.chat.engine import create_conversation
from services.chat.models import ChatModelProvider
from services.models.shared import autostart_process_monitor
from services.voice import asr_prompt, audio_config
from services.voice.brain import Utterance, VoiceBrain
from services.voice.orchestrator import CallOrchestrator

ASR_HOST = os.environ.get("CLINIC_ASR_HOST", "clinic-asr")
TTS_HOST = os.environ.get("CLINIC_TTS_HOST", "clinic-tts")
SPEECH_PORT = int(os.environ.get("CLINIC_SPEECH_PORT", "8000"))
SILENCE_MS = 400  # ADR 0004 / 0025: Silero VAD end-of-turn
MAX_CALLS = int(os.environ.get("CLINIC_VOICE_MAX_CALLS", "4"))  # = clinic-asr streams
TTS_TIMEOUT_S = 5.0


class SpeechUnavailable(RuntimeError):
    pass


# -- clinic-tts client (HTTP/1.1, streamed body) ------------------------------------------------
async def _post_stream(host: str, port: int, path: str, body: dict) -> AsyncIterator[bytes]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), TTS_TIMEOUT_S)
    try:
        writer.write(
            f"POST {path} HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n".encode()
            + data
        )
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TTS_TIMEOUT_S)
        status = int(head.split(b" ", 2)[1])
        headers = {
            k.strip().lower(): v.strip()
            for k, _, v in (ln.decode("latin-1").partition(":") for ln in head.split(b"\r\n")[1:])
            if k
        }
        if status != 200:
            raise SpeechUnavailable(f"tts.http_{status}")
        if headers.get("transfer-encoding", "").lower() == "chunked":
            while True:
                size = int((await reader.readuntil(b"\r\n")).strip().split(b";")[0], 16)
                if size == 0:
                    break
                chunk = await reader.readexactly(size)
                await reader.readexactly(2)
                yield chunk
        else:
            n = int(headers.get("content-length", "0"))
            if n:
                yield await reader.readexactly(n)
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


class TtsSpeaker:
    """Cached template audio for exactly the approved content (ADR 0025 §4, H03-C12) + live slot
    audio; any refusal (stale / missing cache, 409/422) -> runtime TTS of the same gate-rendered
    TTS text. It never speaks anything but an Utterance's own text."""

    def __init__(self, on_fallback=None, host: str = TTS_HOST, port: int = SPEECH_PORT) -> None:  # noqa: ANN001
        self.host, self.port, self.on_fallback = host, port, on_fallback

    async def stream(self, utt: Utterance) -> AsyncIterator[bytes]:
        if utt.version and utt.content_sha256:
            body = {"key": utt.template_key, "version": utt.version,
                    "content_sha256": utt.content_sha256, "lang": utt.language,
                    "slots": utt.slots}  # fmt: skip
            gen = _post_stream(self.host, self.port, "/v1/template", body)
            try:
                first = await gen.__anext__()
            except (SpeechUnavailable, StopAsyncIteration) as exc:
                await gen.aclose()
                if self.on_fallback:
                    await self.on_fallback(utt.template_key, str(exc) or "empty")
            else:
                yield first
                async for chunk in gen:
                    yield chunk
                return
        async for chunk in _post_stream(self.host, self.port, "/v1/speak",
                                        {"lang": utt.language, "text": utt.text}):  # fmt: skip
            yield chunk


class WsClient:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.lock = asyncio.Lock()
        self.closed = False

    async def audio(self, pcm: bytes) -> None:
        if not self.closed:
            async with self.lock:
                await self.ws.send_bytes(pcm)

    async def control(self, event: dict) -> None:
        if not self.closed:
            async with self.lock:
                await self.ws.send_text(json.dumps(event))


# -- app ----------------------------------------------------------------------------------------
def create_app() -> FastAPI:
    configure_logging()
    log_to_stderr()  # codes and numbers only (H11-C6)
    app = FastAPI(title="clinic-voice", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.calls = 0
    app.state.models = ChatModelProvider(channel="voice")
    # H-1: identity check from startup and every 180 s (env flag set in compose only; never in
    # unit tests). Non-blocking: the first check runs on the monitor thread.
    app.state.endpoint_monitor = autostart_process_monitor()
    app.state.metrics = []  # recent call metrics (codes and timings only)
    # Per-language VAD / barge-in / unclear-audio settings (ADR 0030 §3); a bad override file
    # stops the service at start (never silently ignored).
    app.state.audio = audio_config.load()

    @app.get("/voice/health")
    def health() -> dict:
        return {"status": "ok", "service": "clinic-voice", "calls": app.state.calls,
                "max_calls": MAX_CALLS}  # fmt: skip

    @app.get("/voice/metrics")
    def metrics() -> dict:
        return {"calls": app.state.metrics[-50:]}

    @app.websocket("/voice/call")
    async def call(ws: WebSocket) -> None:
        await ws.accept()
        client = WsClient(ws)
        if app.state.calls >= MAX_CALLS:
            await client.control({"type": "busy"})
            await ws.close()
            return
        app.state.calls += 1
        try:
            await _run_call(ws, client, app)
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001 - never silence: the page shows the front desk
            log_event("voice.call_error", reason_code=type(exc).__name__)
            with contextlib.suppress(Exception):
                await client.control({"type": "unavailable"})
        finally:
            client.closed = True
            app.state.calls -= 1
            with contextlib.suppress(Exception):
                await ws.close()

    return app


async def _run_call(ws: WebSocket, client: WsClient, app: FastAPI) -> None:
    import websockets  # noqa: PLC0415 - only in the voice service

    settings = get_settings()

    def connect() -> psycopg.Connection:
        return psycopg.connect(
            **settings.conn_kwargs("app", settings.clinic_db_name),
            autocommit=True,
            options="-c search_path=clinic -c statement_timeout=15000",
            connect_timeout=5,
        )

    conn = await asyncio.to_thread(connect)
    rules_conn = await asyncio.to_thread(connect)  # partial rules + events: never wait on models
    try:
        conv, _token = await asyncio.to_thread(create_conversation, conn, "en", "voice")
        models = await asyncio.to_thread(app.state.models.get)
        brain = VoiceBrain(conn, conv, models)
        rules_brain = VoiceBrain(rules_conn, conv, None)  # rules only: no model is ever called
        await asyncio.to_thread(brain.event, "call_started", ai_available=models is not None)
        if models is None:
            await client.control({"type": "ai_unavailable"})  # the page shows the front desk

        orch: CallOrchestrator | None = None

        async def fallback(key: str, why: str) -> None:
            if orch is not None:
                await orch._rules("event", "tts_fallback", template_key=key, reason=why)

        try:
            asr = await websockets.connect(
                f"ws://{ASR_HOST}:{SPEECH_PORT}/v1/stream?silence_ms="
                f"{app.state.audio['en'].vad.silence_ms}",
                open_timeout=3, max_size=2**20)  # fmt: skip
        except Exception:  # noqa: BLE001 - no ASR: keypad menu (1/2 consent, 0 staff)
            asr = None
            await client.control({"type": "asr_unavailable"})

        async def asr_control(msg: dict) -> None:
            if asr is not None:
                await asr.send(json.dumps(msg))

        if asr is not None and asr_prompt.enabled():  # ADR 0040 §3: OFF by default
            with contextlib.suppress(Exception):  # priming is optional; the call goes on
                text = asr_prompt.prompt_text(await asyncio.to_thread(brain.provider_terms))
                await asr_control({"type": "prompt", "text": text})
                await asyncio.to_thread(brain.event, "asr_prompt", chars=len(text))

        orch = CallOrchestrator(brain, TtsSpeaker(fallback), client, rules_brain=rules_brain,
                                keypad=asr is None or models is None, audio=app.state.audio,
                                asr_control=asr_control,
                                # ADR 0041 §5: the /call test panel; never in production
                                show_heard=settings.clinic_deploy_profile
                                != "production")  # fmt: skip

        async def asr_reader() -> None:
            nonlocal asr
            assert asr is not None  # noqa: S101
            try:
                async for msg in asr:
                    if isinstance(msg, str):
                        await orch.feed(json.loads(msg))
            except Exception as exc:  # noqa: BLE001 - handled below: the call carries on by keypad
                log_event("voice.asr_stream_lost", reason_code=type(exc).__name__)
            if orch.listening_to_asr and orch.state.value != "ended":
                asr = None  # ASR went away mid-call: keypad menu, never a dead end (item 7)
                await orch._rules("event", "asr_down")
                await client.control({"type": "asr_unavailable"})
                await orch.keypad_mode("asr_down")

        await orch.start()
        reader = asyncio.create_task(asr_reader()) if asr else None
        try:
            while True:
                msg = await receive_or_ended(ws, orch.ended)
                if msg is None:  # ADR 0041: a silent call was ended politely
                    with contextlib.suppress(Exception):
                        await ws.close()
                    break
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    if not orch.accepts_audio():
                        continue  # push-to-talk: outside the hold the microphone is ignored
                    if asr is not None and orch.listening_to_asr:
                        await asr.send(msg["bytes"])
                    elif asr is not None and not orch.listening_to_asr:
                        await asr.close()  # consent declined: nothing more is transcribed
                        asr = None
                    continue
                ev = json.loads(msg.get("text") or "{}")
                digit = str(ev.get("digit", ""))
                if ev.get("type") == "key" and len(digit) == 1 and digit in "0123456789*":
                    await orch.on_key(digit)
                elif ev.get("type") == "interrupt":
                    await orch.on_interrupt(str(ev.get("source", "keyboard"))[:16])
                elif ev.get("type") == "barge_mode":  # ADR 0040: "Let me interrupt by speaking"
                    await orch.set_speech_barge(ev.get("speech") is True)
                elif ev.get("type") == "ptt":
                    if "mode" in ev:
                        ms = await orch.set_ptt(bool(ev["mode"]))
                    elif ev.get("down"):
                        await orch.ptt_press()
                        ms = 0
                    else:
                        ms = await orch.ptt_release()
                    if ms and asr is not None and orch.listening_to_asr:
                        await asr.send(silence(ms))  # the ASR's end-of-turn closes the turn now
                elif ev.get("type") == "text":
                    await orch.on_text(str(ev.get("value", ""))[:2000])
                elif ev.get("type") == "digits":
                    await orch.on_digits(str(ev.get("value", ""))[:15])
                elif ev.get("type") == "keypad":
                    await orch.keypad_mode("caller_choice")
                elif ev.get("type") == "stopped":
                    app.state.metrics.append({"client_stop_ms": float(ev.get("ms", -1))})
                elif ev.get("type") == "hangup":
                    break
        finally:
            await orch.end()
            if reader:
                reader.cancel()
            if asr is not None:
                with contextlib.suppress(Exception):
                    await asr.close()
            app.state.metrics.append({
                "barge_in_ms": [round(x, 2) for x in orch.metrics.barge_in_ms],
                "interrupt_ms": [round(x, 2) for x in orch.metrics.interrupt_ms],
                "first_audio_ms": [round(x, 2) for x in orch.metrics.first_audio_ms],
                "stages": orch.metrics.stages,
            })  # fmt: skip
    finally:
        await asyncio.to_thread(conn.close)
        await asyncio.to_thread(rules_conn.close)


async def receive_or_ended(ws: WebSocket, ended: asyncio.Event) -> dict | None:
    """The next browser message, or None once the call itself has ended."""
    if ended.is_set():
        return None
    got = asyncio.ensure_future(ws.receive())
    over = asyncio.ensure_future(ended.wait())
    try:
        await asyncio.wait({got, over}, return_when=asyncio.FIRST_COMPLETED)
        return got.result() if got.done() else None
    finally:
        over.cancel()
        if not got.done():
            got.cancel()


def silence(ms: int) -> bytes:
    """`ms` of 16 kHz PCM16 silence (whole 32 ms VAD frames)."""
    frames = -(-ms // 32)
    return bytes(frames * 512 * 2)


app = create_app()
