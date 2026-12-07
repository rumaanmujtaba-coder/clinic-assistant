"""Voice call orchestrator (Phase 7 part 2, ADR 0026): one asyncio pipeline per call.

Frames in: caller audio -> clinic-asr stream (Silero VAD 400 ms, partials, final) and keypad
digits. Frames out: PCM16 audio of gate-passed utterances only, and control events for the
browser phone. Pipecat was not added (ADR 0026 §2): the pipeline is this small state machine,
with every I/O behind a port so it is tested without audio, GPUs or a network.

Order of authority on every ASR event (H01-C1, rule 2):
1. `partial` -> the red-flag RULES at once (`brain.partial`). An emergency raised on a partial
   INTERRUPTS: playback stops, queued output is cancelled, and the emergency template + hand-off
   offer (already sent through the gate and recorded, staff already alerted) are spoken now; the
   end of the turn is not awaited.
2. `final` -> the same brain as chat (`brain.final`: rules ∪ classifier v5, guard B v3 with the
   voice timeouts and the limiter, constrained replies, intent), whose approved templates are
   spoken. A `suspect` final (ASR hallucination flag, H01-C10) runs the rules and asks again.
3. Key 0 or the word "staff" -> transfer, in every state, before anything else.

Call opening: the AI disclosure + transcript consent + language choice (EN then UR template
audio). Key 1 / "yes" (English or Urdu script / Roman Urdu) = consent + language; key 2 = consent
+ Urdu; "no" = declined; no answer = asked once more, then treated as declined. Declined or
timed out -> `voice.consent_declined`, front desk alerted, and the caller's audio is no longer
sent to ASR (nothing is transcribed without consent). Before consent the rules run on what ASR
heard of the answer, but nothing is stored as a transcript.

Barge-in: `speech_start` while audio plays -> playback task cancelled, the browser told to flush
its buffer, queued utterances dropped, the in-flight turn's reply dropped (generation counter);
the stop latency is measured and recorded (`barge_in` event). Safety utterances are protected:
the emergency, urgent and "AI unavailable" templates are never cut by barge-in (key 0 still
transfers), and are never dropped from the queue.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import re
import time
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from services.chat.engine import STAFF_WORDS
from services.voice.brain import Utterance, VoiceTurn

PROTECTED = frozenset({"safety.emergency_advice", "safety.urgent_review_notice",
                       "safety.ai_unavailable_handoff"})  # fmt: skip
VOICE_STAFF_WORDS = STAFF_WORDS | {"اسٹاف", "سٹاف", "staff please", "staff, please",
                                   "operator please", "reception", "receptionist",
                                   "front desk"}  # fmt: skip
YES_EN = {"yes", "yeah", "yep", "ok", "okay", "sure", "continue", "english", "yes please",
          "ok please", "okay please"}  # fmt: skip
YES_UR = {"haan", "han", "ha", "ji", "jee", "ji haan", "jee haan", "haan ji", "theek hai", "ہاں",
          "جی", "جی ہاں", "ہاں جی", "ٹھیک ہے", "हाँ", "जी", "जी हाँ", "urdu", "اردو", "उर्दू",
          "haan urdu", "ji urdu", "jee urdu"}  # fmt: skip
NO_EN = {"no", "nope", "no thanks", "no thank you"}
NO_UR = {"nahi", "nahin", "nai", "ji nahi", "jee nahi", "نہیں", "جی نہیں", "नहीं", "जी नहीं"}
CONSENT_WAIT_S = 12.0  # silence after the disclosure before asking again (then: declined)


class State(enum.Enum):
    CONSENT = "consent"
    ACTIVE = "active"
    TRANSFERRED = "transferred"
    DECLINED = "declined"
    ENDED = "ended"


class Brain(Protocol):
    def disclosure(self) -> list[Utterance]: ...
    def consent(self, given: bool, method: str, language: str) -> list[Utterance]: ...
    def consent_timeout(self, language: str) -> list[Utterance]: ...
    def request_staff(self, method: str, language: str) -> list[Utterance]: ...
    def partial(self, text: str, language: str) -> VoiceTurn: ...
    def final(self, text: str) -> VoiceTurn: ...
    def repeat(self, language: str) -> list[Utterance]: ...
    def event(self, kind: str, **detail: Any) -> None: ...


class Speaker(Protocol):
    def stream(self, utt: Utterance) -> AsyncIterator[bytes]: ...


class Client(Protocol):
    async def audio(self, pcm: bytes) -> None: ...
    async def control(self, event: dict) -> None: ...


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFC", text).strip().lower()
    t = re.sub(r"[.!?،۔؟,]+$", "", t).strip()
    return re.sub(r"\s+", " ", t)


def is_staff_request(text: str) -> bool:
    return _fold(text) in VOICE_STAFF_WORDS


def consent_answer(text: str) -> tuple[bool, str] | None:
    """(given, language) for a closed list of whole answers; None = not understood (asked
    again). Free text is never consent."""
    t = _fold(text)
    for words, answer in ((YES_EN, (True, "en")), (YES_UR, (True, "ur")),
                          (NO_EN, (False, "en")), (NO_UR, (False, "ur"))):  # fmt: skip
        if t in words:
            return answer
    return None


@dataclass
class Metrics:
    barge_in_ms: list[float] = field(default_factory=list)  # speech_start -> playback cancelled
    interrupt_ms: list[float] = field(default_factory=list)  # emergency partial -> first audio
    first_audio_ms: list[float] = field(default_factory=list)  # final received -> first audio


class CallOrchestrator:
    def __init__(self, brain: Brain, speaker: Speaker, client: Client, *,
                 rules_brain: Brain | None = None,
                 run_sync: Callable[..., Awaitable[Any]] | None = None,
                 consent_wait_s: float = CONSENT_WAIT_S,
                 bytes_per_s: int = 48_000, lead_s: float = 0.25) -> None:  # fmt: skip
        self.brain, self.speaker, self.client = brain, speaker, client
        # Partial-transcript rules and call events use their own brain (own DB connection), so a
        # final turn waiting on the models never delays the rules on the next partial.
        self.rules_brain = rules_brain or brain
        self.consent_wait_s = consent_wait_s
        self.bytes_per_s, self.lead_s = bytes_per_s, lead_s  # PCM16 24 kHz mono = 48 000 B/s
        # Brain calls touch the database: run them off the event loop, one at a time per brain.
        self._run_sync = run_sync or asyncio.to_thread
        self._brain_lock = asyncio.Lock()
        self._rules_lock = self._brain_lock if rules_brain is None else asyncio.Lock()
        self._finals: asyncio.Queue[dict] = asyncio.Queue()
        self._final_worker: asyncio.Task | None = None
        self.emergency_spoken = False
        self.state = State.CONSENT
        self.language = "en"
        self.queue: list[tuple[Utterance, int]] = []
        self.gen = 0  # bumped by barge-in / interrupt: replies of an older generation are dropped
        self.current: Utterance | None = None
        self._play_task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._consent_task: asyncio.Task | None = None
        self._consent_asks = 0
        self.metrics = Metrics()
        self._t_final: float | None = None
        self._t_interrupt: float | None = None
        self._player: asyncio.Task | None = None

    # -- helpers ---------------------------------------------------------------------------------
    async def _brain(self, fn: Callable[..., Any], *args: Any, **kw: Any) -> Any:
        async with self._brain_lock:
            return await self._run_sync(fn, *args, **kw)

    async def _rules(self, name: str, *args: Any, **kw: Any) -> Any:
        async with self._rules_lock:
            return await self._run_sync(getattr(self.rules_brain, name), *args, **kw)

    async def feed(self, ev: dict) -> None:
        """Entry point for the live ASR stream: speech_start and partials are handled at once;
        finals are queued and handled in order by one worker (a final turn can take seconds)."""
        if ev.get("type") == "final":
            self._finals.put_nowait(ev)
            if self._final_worker is None:
                self._final_worker = asyncio.create_task(self._finals_loop())
        else:
            await self.on_asr(ev)

    async def _finals_loop(self) -> None:
        while self.state is not State.ENDED:
            ev = await self._finals.get()
            try:
                await self.on_asr(ev)
            except Exception:  # noqa: BLE001 - the next turn still works; staff via key 0
                await self.client.control({"type": "error", "code": "turn.failed"})

    def _emergency(self, utts: list[Utterance]) -> list[Utterance]:
        """The emergency template + hand-off offer are spoken once per call even if the partial
        rules and the final turn both raised the emergency (both are recorded as sent)."""
        if self.emergency_spoken:
            once = ("safety.emergency_advice", "safety.handoff_offer")
            return [u for u in utts if u.template_key not in once]
        self.emergency_spoken = True
        return utts

    @property
    def listening_to_asr(self) -> bool:
        """Audio goes to ASR only while the call may be transcribed."""
        return self.state in (State.CONSENT, State.ACTIVE, State.TRANSFERRED)

    @property
    def playing(self) -> bool:
        return self.current is not None or bool(self.queue)

    async def _set_state(self, s: State) -> None:
        self.state = s
        await self.client.control({"type": "state", "state": s.value})

    # -- output ----------------------------------------------------------------------------------
    def say(self, utts: list[Utterance], gen: int | None = None) -> None:
        g = self.gen if gen is None else gen
        for u in utts:
            if g != self.gen and u.template_key not in PROTECTED:
                continue  # a barge-in happened since this turn started: the reply is dropped
            self.queue.append((u, g))
        self._wake.set()

    async def _cancel_playback(self, *, keep_protected: bool) -> list[str]:
        """Stop what is playing (unless protected and keep_protected) and drop the queue."""
        dropped = [u.message_id for u, _ in self.queue
                   if not (keep_protected and u.template_key in PROTECTED)]  # fmt: skip
        self.queue = [(u, g) for u, g in self.queue
                      if keep_protected and u.template_key in PROTECTED]  # fmt: skip
        cur = self.current
        if cur is not None and not (keep_protected and cur.template_key in PROTECTED):
            dropped.append(cur.message_id)
            if self._play_task is not None:
                self._play_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._play_task
            self.current = None
            await self.client.control({"type": "stop"})
        return dropped

    async def _play_one(self, u: Utterance) -> None:
        """Send the utterance's audio paced to real time, at most `lead_s` ahead of what the
        caller hears, so `playing` is true exactly while the caller hears it and a stop leaves
        at most `lead_s` in the browser's buffer (flushed by the `stop` control)."""
        first = True
        t0 = time.perf_counter()
        sent_s = 0.0
        step = max(2, int(self.bytes_per_s * 0.1) // 2 * 2)  # 100 ms pieces
        async for chunk in self.speaker.stream(u):
            if first:
                first = False
                t0 = now = time.perf_counter()
                if self._t_interrupt is not None:
                    self.metrics.interrupt_ms.append((now - self._t_interrupt) * 1000)
                    self._t_interrupt = None
                elif self._t_final is not None:
                    self.metrics.first_audio_ms.append((now - self._t_final) * 1000)
                    self._t_final = None
                await self.client.control({"type": "speaking", "template_key": u.template_key})
            for i in range(0, len(chunk), step):
                piece = chunk[i : i + step]
                ahead = sent_s - (time.perf_counter() - t0)
                if ahead > self.lead_s:
                    await asyncio.sleep(ahead - self.lead_s)
                await self.client.audio(piece)
                sent_s += len(piece) / self.bytes_per_s
        rest = sent_s - (time.perf_counter() - t0)
        if rest > 0:
            await asyncio.sleep(rest)  # still being heard: barge-in can still cut it

    async def player(self) -> None:
        """Plays queued utterances in order, one at a time."""
        while self.state is not State.ENDED:
            if not self.queue:
                self._wake.clear()
                if not self.queue:
                    await self._wake.wait()
                continue
            u, _ = self.queue.pop(0)
            self.current = u
            self._play_task = asyncio.create_task(self._play_one(u))
            try:
                await self._play_task
            except asyncio.CancelledError:
                if self.state is State.ENDED:
                    raise
            except Exception:  # noqa: BLE001 - one utterance failed: carry on with the next
                await self.client.control({"type": "error", "code": "tts.failed"})
            finally:
                if self.current is u:
                    self.current = None
                self._play_task = None
            if not self.queue:
                await self.client.control({"type": "listening"})

    # -- call lifecycle --------------------------------------------------------------------------
    async def start(self) -> None:
        self._player = asyncio.create_task(self.player())
        await self.client.control({"type": "state", "state": self.state.value})
        self.say(await self._brain(self.brain.disclosure))
        self._arm_consent_timer()

    def _arm_consent_timer(self) -> None:
        if self._consent_task is not None:
            self._consent_task.cancel()
        self._consent_task = asyncio.create_task(self._consent_timer())

    async def _consent_timer(self) -> None:
        # Wait for the disclosure to finish playing, then for an answer.
        while self.playing:
            await asyncio.sleep(0.05)
        await asyncio.sleep(self.consent_wait_s)
        if self.state is not State.CONSENT:
            return
        self._consent_asks += 1
        if self._consent_asks < 2:
            self.say(await self._brain(self.brain.disclosure))
            self._arm_consent_timer()
            return
        self.say(await self._brain(self.brain.consent_timeout, self.language))
        await self._set_state(State.DECLINED)

    async def end(self) -> None:
        if self.state is State.ENDED:
            return
        with contextlib.suppress(Exception):
            await self._rules("event", "call_ended", state=self.state.value)
        self.state = State.ENDED
        for t in (self._consent_task, self._play_task, self._player, self._final_worker):
            if t is not None:
                t.cancel()
        self._wake.set()

    # -- inputs ----------------------------------------------------------------------------------
    async def on_key(self, digit: str) -> None:
        if self.state is State.ENDED:
            return
        if digit == "0":
            await self._staff("key")
            return
        if self.state is State.CONSENT and digit in ("1", "2"):
            await self._consent(True, "key", "en" if digit == "1" else "ur")
            return
        if self.state is State.ACTIVE and digit.isdigit():
            await self._final_turn(digit, typed=True)  # a keypad digit = a constrained reply

    async def _staff(self, method: str) -> None:
        if self.state in (State.ENDED,):
            return
        if self._consent_task is not None:
            self._consent_task.cancel()
        await self._cancel_playback(keep_protected=True)
        self.gen += 1
        self.say(await self._brain(self.brain.request_staff, method, self.language))
        if self.state is not State.DECLINED:
            await self._set_state(State.TRANSFERRED)

    async def _consent(self, given: bool, method: str, language: str) -> None:
        if self._consent_task is not None:
            self._consent_task.cancel()
        self.language = language
        await self._cancel_playback(keep_protected=True)
        self.say(await self._brain(self.brain.consent, given, method, language))
        await self._set_state(State.ACTIVE if given else State.DECLINED)

    async def on_asr(self, ev: dict) -> None:
        kind = ev.get("type")
        if self.state is State.ENDED or not self.listening_to_asr:
            return
        if kind == "speech_start":
            await self._barge_in(ev)
        elif kind == "partial":
            await self._partial(ev.get("text") or "")
        elif kind == "final":
            await self._final(ev)

    async def _barge_in(self, ev: dict) -> None:
        t0 = time.perf_counter()
        if not self.playing:
            return
        protected = self.current is not None and self.current.template_key in PROTECTED
        dropped = await self._cancel_playback(keep_protected=True)
        self.gen += 1
        ms = (time.perf_counter() - t0) * 1000
        if not protected:
            self.metrics.barge_in_ms.append(ms)
        await self._rules("event", "barge_in", stop_ms=round(ms, 2), cancelled=len(dropped),
                          protected_kept=protected)  # fmt: skip

    async def _partial(self, text: str) -> None:
        if not text.strip():
            return
        t0 = time.perf_counter()
        turn: VoiceTurn = await self._rules("partial", text, self.language)
        if turn.raised_emergency and not self.emergency_spoken:
            # Interrupt NOW: nothing playing or queued may delay the emergency template.
            self._t_interrupt = t0
            if self._consent_task is not None:
                self._consent_task.cancel()
            await self._cancel_playback(keep_protected=False)
            self.gen += 1
            self.say(self._emergency(turn.utterances))
            await self.client.control({"type": "emergency"})
            if self.state is State.CONSENT:
                await self._set_state(State.TRANSFERRED)
        elif turn.utterances:
            self.say(self._emergency(turn.utterances) if turn.raised_emergency
                     else turn.utterances)  # fmt: skip

    async def _final(self, ev: dict) -> None:
        text = ev.get("text") or ""
        if is_staff_request(text):
            await self._rules("partial", text, self.language)  # the rules still run
            await self._staff("speech")
            return
        if self.state is State.CONSENT:
            turn = await self._rules("partial", text, self.language)  # rules, nothing stored
            if turn.utterances:
                self.say(self._emergency(turn.utterances))
            if turn.emergency:
                return
            ans = consent_answer(text)
            if ans is not None:
                await self._consent(ans[0], "speech", ans[1])
            return
        if self.state is State.TRANSFERRED:
            turn = await self._rules("partial", text, self.language)  # rules only
            self.say(self._emergency(turn.utterances))
            return
        if ev.get("suspect"):
            turn = await self._rules("partial", text, self.language)
            self.say(self._emergency(turn.utterances))
            if not turn.emergency:
                self.say(await self._brain(self.brain.repeat, self.language))
            return
        await self._final_turn(text)

    async def _final_turn(self, text: str, *, typed: bool = False) -> None:
        gen = self.gen
        self._t_final = time.perf_counter()
        turn: VoiceTurn = await self._brain(self.brain.final, text)
        if turn.raised_emergency and not self.emergency_spoken:
            await self._cancel_playback(keep_protected=False)
            self.gen += 1
            self.say(self._emergency(turn.utterances))
            await self.client.control({"type": "emergency"})
            return
        if turn.raised_emergency:
            self.say(self._emergency(turn.utterances), gen)
            return
        self.say(turn.utterances, gen)
