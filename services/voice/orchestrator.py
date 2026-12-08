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

Suspect transcripts (item 10, H01-C10): a final ASR flagged `suspect` (noise at the end of speech,
a typical hallucination) is NEVER acted on as an intent, a consent answer, an identity answer or
a staff word: the rules run on it (uncertainty may only raise) and the caller is asked again.

Keypad menu (item 7): when ASR or the AI is unavailable, or the caller chooses it (on-screen
"keypad menu" button), keys mean 1 book, 2 cancel / change, 0 staff -> callback queue or transfer,
with no AI and no transcript. The same menu follows a declined consent. The call never dead-ends.

Identity (item 6): when the brain needs a verified caller it returns `pending`; the orchestrator
then collects identifier -> date of birth -> one-time code (spoken, or typed on the screen's
digit entry; DTMF 0 stays "staff"). Each answer is parsed closed-world (services.voice.spoken);
anything that does not parse leaves the identity flow and goes through the full turn pipeline.

Staff takeover (item 8): a watcher polls the conversation's mode and new staff messages; while
staff hold the call the AI says nothing, the caller's speech is transcribed live for the console
(rules still run), and staff text (already checked by the staff-message checks) is spoken.

No silence (owner decision 2026-12-08): every answered final arms a watchdog. If no reply (other
than the hold message) has started or been queued 1.5 s after the turn, the approved
`voice.one_moment` is spoken; if there is still none at 6 s, the call goes to staff
(`voice.transfer` + front-desk alert, audited `turn_timeout`), the late reply is dropped, and if
no member of staff takes the call within STAFF_WAIT_S the keypad menu is offered. The hold and
the hand-off use the rules brain (own connection), so a stuck model turn cannot delay them.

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
from services.voice.spoken import spoken_code, spoken_date, spoken_digits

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
KEYPAD_WORDS = {"keypad", "keypad menu", "buttons", "use the keypad", "کی پیڈ", "بٹن"}
STAFF_POLL_S = 0.3
HOLD_S = 1.5  # no reply by then: "one moment please"
GIVE_UP_S = 6.0  # still nothing: the call goes to staff
STAFF_WAIT_S = 30.0  # staff did not take the call: keypad menu
HOLD_KEY = "voice.one_moment"
CONSENT_WAIT_S = 12.0  # silence after the disclosure before asking again (then: declined)


class State(enum.Enum):
    CONSENT = "consent"
    ACTIVE = "active"
    TRANSFERRED = "transferred"
    DECLINED = "declined"
    KEYPAD = "keypad"  # keypad menu only: no AI, no transcript
    STAFF = "staff"  # staff have taken the call over
    ENDED = "ended"


class Brain(Protocol):
    def disclosure(self) -> list[Utterance]: ...
    def consent(self, given: bool, method: str, language: str, *,
                keypad: bool = False) -> list[Utterance]: ...  # fmt: skip
    def keypad_menu(self, language: str, reason: str | None = None) -> list[Utterance]: ...
    def keypad_choice(self, choice: str, language: str) -> list[Utterance]: ...
    def listen(self, text: str) -> VoiceTurn: ...
    def identity_heard(self, step: str) -> None: ...
    def identity_prompt(self, step: str, language: str) -> list[Utterance]: ...
    def identity_check(self, digits: str, dob: Any, language: str
                       ) -> tuple[str, list[Utterance]]: ...  # fmt: skip
    def identity_code(self, code: str, pending: Any, language: str
                      ) -> tuple[str, list[Utterance]]: ...  # fmt: skip
    def staff_poll(self, after_id: int) -> tuple[str, list[tuple[int, str, str | None]]]: ...
    def staff_utterance(self, message_id: int) -> Utterance | None: ...
    def hold(self, language: str) -> list[Utterance]: ...
    def turn_timeout(self, language: str) -> list[Utterance]: ...
    def last_message_id(self) -> int: ...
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


def is_keypad_request(text: str) -> bool:
    return _fold(text) in KEYPAD_WORDS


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
    # per-stage breakdown of each answered final: brain (rules, classifier, guard B, intent,
    # gate) and speaker (TTS first byte); end of speech -> final is measured by the client.
    stages: list[dict[str, float]] = field(default_factory=list)


class CallOrchestrator:
    def __init__(self, brain: Brain, speaker: Speaker, client: Client, *,
                 rules_brain: Brain | None = None,
                 run_sync: Callable[..., Awaitable[Any]] | None = None,
                 consent_wait_s: float = CONSENT_WAIT_S, keypad: bool = False,
                 staff_poll_s: float | None = STAFF_POLL_S,
                 hold_s: float = HOLD_S, give_up_s: float = GIVE_UP_S,
                 staff_wait_s: float = STAFF_WAIT_S,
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
        self.keypad = keypad  # ASR / AI unavailable, or the caller chose the keypad menu
        self.ident: dict[str, Any] | None = None  # identity step in progress (in memory only)
        self.staff_poll_s = staff_poll_s
        self._watcher: asyncio.Task | None = None
        self._seen_id = 0
        self._t_brain: float | None = None
        self.hold_s, self.give_up_s, self.staff_wait_s = hold_s, give_up_s, staff_wait_s
        self._turn_seq = 0
        self._said_seq = 0  # the latest turn for which a (non-hold) utterance was queued
        self._watchdogs: set[asyncio.Task] = set()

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
        return self.state in (State.CONSENT, State.ACTIVE, State.TRANSFERRED, State.STAFF)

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
            if u.template_key != HOLD_KEY:
                self._said_seq = self._turn_seq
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
                    if self._t_brain is not None:
                        self.metrics.stages.append({
                            "brain_ms": round((self._t_brain - self._t_final) * 1000, 2),
                            "speak_ms": round((now - self._t_brain) * 1000, 2)})  # fmt: skip
                    self._t_final = self._t_brain = None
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
        if self.staff_poll_s and hasattr(self.rules_brain, "staff_poll"):
            self._seen_id = await self._rules("last_message_id")
            self._watcher = asyncio.create_task(self._watch_staff())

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
        for t in (self._consent_task, self._play_task, self._player, self._final_worker,
                  self._watcher, *self._watchdogs):  # fmt: skip
            if t is not None:
                t.cancel()
        self._wake.set()

    # -- inputs ----------------------------------------------------------------------------------
    async def on_key(self, digit: str) -> None:
        if self.state is State.ENDED:
            return
        if digit == "0":
            await self._staff("key")  # 0 = staff in EVERY state (H13-C5)
            return
        if self.state is State.CONSENT and digit in ("1", "2"):
            await self._consent(True, "key", "en" if digit == "1" else "ur")
            return
        if self.state in (State.KEYPAD, State.DECLINED):
            if digit in ("1", "2"):
                self.say(await self._brain(self.brain.keypad_choice,
                                           "book" if digit == "1" else "change",
                                           self.language))  # fmt: skip
            else:
                self.say(await self._brain(self.brain.keypad_menu, self.language))
            return
        if self.state is State.ACTIVE and digit.isdigit() and self.ident is None:
            self._arm_watchdog()
            await self._final_turn(digit, typed=True)  # a keypad digit = a constrained reply

    async def on_digits(self, value: str) -> None:
        """Typed digit entry (screen) for an identity step: MRN / phone, DDMMYYYY, the code."""
        if self.state is not State.ACTIVE or self.ident is None:
            return
        if not (value.isascii() and value.isdigit() and 4 <= len(value) <= 15):
            self.say(await self._brain(self.brain.identity_prompt, self.ident["step"],
                                       self.language))  # fmt: skip
            return
        step = self.ident["step"]
        if step == "dob":
            v: Any = (
                spoken_date(f"{value[:2]}/{value[2:4]}/{value[4:]}") if len(value) == 8 else None
            )
        elif step == "code":
            v = value if len(value) == 6 else None
        else:
            v = value
        if v is None:
            self.say(await self._brain(self.brain.identity_prompt, step, self.language))
            return
        self._arm_watchdog()
        await self._brain(self.brain.identity_heard, step)
        await self._identity_value(step, v)

    async def keypad_mode(self, reason: str) -> None:
        """Switch to the keypad menu (ASR down mid-call, AI down, or the caller chose it)."""
        self.keypad = True
        self.ident = None
        await self.client.control({"type": "keypad", "reason": reason})
        if self.state in (State.ACTIVE, State.TRANSFERRED):
            await self._cancel_playback(keep_protected=True)
            self.gen += 1
            self.say(await self._rules("keypad_menu", self.language, reason))
            await self._set_state(State.KEYPAD)

    async def _staff(self, method: str) -> None:
        if self.state in (State.ENDED,):
            return
        self.ident = None
        if self._consent_task is not None:
            self._consent_task.cancel()
        await self._cancel_playback(keep_protected=True)
        self.gen += 1
        self.say(await self._brain(self.brain.request_staff, method, self.language))
        if self.state not in (State.DECLINED, State.STAFF):
            await self._set_state(State.TRANSFERRED)

    async def _consent(self, given: bool, method: str, language: str) -> None:
        if self._consent_task is not None:
            self._consent_task.cancel()
        self.language = language
        await self._cancel_playback(keep_protected=True)
        kw = {"keypad": True} if self.keypad else {}
        self.say(await self._brain(self.brain.consent, given, method, language, **kw))
        await self._set_state((State.KEYPAD if self.keypad else State.ACTIVE) if given
                              else State.DECLINED)  # fmt: skip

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

    async def _rules_only(self, text: str) -> VoiceTurn:
        turn: VoiceTurn = await self._rules("partial", text, self.language)
        if turn.utterances:
            self.say(self._emergency(turn.utterances))
        return turn

    async def _final(self, ev: dict) -> None:
        text = ev.get("text") or ""
        if ev.get("suspect"):
            # H01-C10: never acted on (no intent, consent, identity or staff word); the rules
            # run (they may only raise) and the caller is asked again.
            turn = await self._rules_only(text)
            if not turn.emergency and self.state not in (State.STAFF, State.TRANSFERRED):
                self.say(await self._brain(self.brain.repeat, self.language))
            return
        if is_staff_request(text):
            await self._rules("partial", text, self.language)  # the rules still run
            await self._staff("speech")
            return
        if self.state is State.CONSENT:
            turn = await self._rules_only(text)  # rules, nothing stored
            if turn.emergency:
                return
            ans = consent_answer(text)
            if ans is not None:
                await self._consent(ans[0], "speech", ans[1])
            return
        if self.state in (State.TRANSFERRED, State.STAFF):
            turn = await self._rules("listen", text)  # transcript for staff + rules
            self.say(self._emergency(turn.utterances))
            return
        if is_keypad_request(text):
            await self._rules("partial", text, self.language)
            await self.keypad_mode("caller_choice")
            return
        self._arm_watchdog()
        if self.ident is not None:
            await self._identity_final(text)
            return
        await self._final_turn(text)

    # -- no silence ------------------------------------------------------------------------------
    def _arm_watchdog(self) -> None:
        self._turn_seq += 1
        t = asyncio.create_task(self._watchdog(self._turn_seq, time.perf_counter()))
        self._watchdogs.add(t)
        t.add_done_callback(self._watchdogs.discard)

    def _replied(self, seq: int, t0: float) -> bool:
        """Something other than the hold was queued for this turn, or the caller moved on."""
        return seq != self._turn_seq or self.state is not State.ACTIVE or self._said_seq >= seq

    async def _watchdog(self, seq: int, t0: float) -> None:
        await asyncio.sleep(max(0.0, t0 + self.hold_s - time.perf_counter()))
        if self._replied(seq, t0):
            return
        self.say(await self._rules("hold", self.language))
        await asyncio.sleep(max(0.0, t0 + self.give_up_s - time.perf_counter()))
        if self._replied(seq, t0):
            return
        # Nothing for ~6 s: the call goes to staff; a late reply of this turn is dropped.
        self.ident = None
        self.gen += 1
        await self._cancel_playback(keep_protected=True)
        self.say(await self._rules("turn_timeout", self.language))
        await self._set_state(State.TRANSFERRED)
        await asyncio.sleep(self.staff_wait_s)
        if self.state is State.TRANSFERRED:
            await self.keypad_mode("staff_unavailable")

    # -- identity steps --------------------------------------------------------------------------
    async def _identity_final(self, text: str) -> None:
        assert self.ident is not None  # noqa: S101
        step = self.ident["step"]
        parse = {"id": spoken_digits, "dob": spoken_date, "code": spoken_code}[step]
        value = parse(text)
        if value is None:
            # Not an identity answer: leave the identity flow; the full pipeline handles it.
            self.ident = None
            await self._final_turn(text)
            return
        turn = await self._rules_only(text)  # a closed-form answer: rules only (ADR 0024 §2.1)
        if turn.emergency:
            self.ident = None
            return
        await self._brain(self.brain.identity_heard, step)
        await self._identity_value(step, value)

    async def _identity_value(self, step: str, value: Any) -> None:
        assert self.ident is not None  # noqa: S101
        lang = self.language
        if step == "id":
            self.ident.update(id=value, step="dob")
            self.say(await self._brain(self.brain.identity_prompt, "dob", lang))
        elif step == "dob":
            status, utts = await self._brain(self.brain.identity_check, self.ident["id"], value,
                                             lang)  # fmt: skip
            self.say(utts)
            if status == "challenge_issued":
                self.ident["step"] = "code"
            elif status == "locked":
                self.ident = None
                await self._staff("identity_locked")
            else:
                self.ident.update(id=None, step="id")
        else:
            status, utts = await self._brain(self.brain.identity_code, value,
                                             self.ident.get("pending"), lang)  # fmt: skip
            self.say(utts)
            if status in ("verified", "locked"):
                self.ident = None
            if status == "locked":
                await self._staff("identity_locked")

    # -- staff takeover --------------------------------------------------------------------------
    async def _watch_staff(self) -> None:
        while self.state is not State.ENDED:
            await asyncio.sleep(self.staff_poll_s or STAFF_POLL_S)
            try:
                mode, rows = await self._rules("staff_poll", self._seen_id)
            except Exception:  # noqa: BLE001, S112 - try again next tick
                continue
            if mode == "human" and self.state not in (State.STAFF, State.DECLINED,
                                                      State.ENDED):  # fmt: skip
                self.ident = None
                await self._cancel_playback(keep_protected=True)
                self.gen += 1
                await self._set_state(State.STAFF)
            for mid, _role, _key in rows:
                self._seen_id = max(self._seen_id, mid)
                u = await self._rules("staff_utterance", mid)
                if u is not None:
                    self.say([u])
            if mode == "ai" and self.state is State.STAFF:
                await self._set_state(State.KEYPAD if self.keypad else State.ACTIVE)

    async def _final_turn(self, text: str, *, typed: bool = False) -> None:
        gen = self.gen
        self._t_final = time.perf_counter()
        turn: VoiceTurn = await self._brain(self.brain.final, text)
        self._t_brain = time.perf_counter()
        if turn.pending is not None and gen == self.gen:
            self.ident = {"step": "id", "id": None, "pending": turn.pending}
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
