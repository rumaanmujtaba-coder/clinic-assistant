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

Key presses (owner item 1, 2026-12-22, ADR 0030 §1): a key is never lost. It acts at once
where interruption is allowed; while a protected (emergency / urgent / AI-unavailable) message
plays it is queued and acted on as soon as that message ends (key 0 alerts staff at once in every
state; its spoken reply follows the protected message). Every key in every state leads to a
prompt: consent (1/2 = language, other = the disclosure again), active (a constrained reply; in an
identity step: the step's prompt), keypad menu / declined (1/2 = callback, other = the menu),
waiting for staff (the hold message), staff holding the call (shown in the staff transcript;
the AI stays silent, the staff-reply hold applies). Keys use the rules brain where no model is
needed, so a model turn in flight never delays them.

No dead air in any state (owner item 2, ADR 0030 §2): besides the turn watchdog above, an idle
loop gives every waiting state a timeout: active / keypad / declined with no caller input for
REPROMPT_S after our last word -> asked again, then the keypad menu (active) or staff (keypad,
declined); waiting for staff -> a short hold message every STAFF_HOLD_EVERY_S, keypad menu +
callback-queue entry after STAFF_WAIT_S; staff holding the call -> the hold message if staff
have not replied STAFF_REPLY_HOLD_S after the caller spoke; a "turn" that never ends (steady
noise) counts as silence after MAX_SPEECH_S. Consent keeps its own timer (asked twice, then the
keypad menu).

Audio while we speak (owner item 4, ADR 0030 §3-4): while an utterance plays, clinic-asr runs the
stricter per-language BARGE profile, so only clear speech into the phone opens a turn (= a
barge-in); speech that starts during a protected message (not cut) is never a normal turn: its
final is "[unclear audio]". Finals are marked "[unclear audio]" (suspect) by clinic-asr's flag or
by the per-language checks in `services.voice.audio_config` (no-speech probability, average
log-probability, compression ratio, duration, energy): never acted on, the rules still run, and
staff see the row greyed out.

Continuous red-flag monitoring (owner item 8, ADR 0030 §6): the classifier + guard B also run on
key 0 / "staff" and on every caller turn while waiting for or talking to staff (background, main
brain; they can only raise). Constrained replies run them inside the brain.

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
import inspect
import os
import re
import time
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from services.api.log import log_event
from services.chat.engine import STAFF_WORDS
from services.intake.flow import CHOICE_REPLIES
from services.voice import audio_config
from services.voice.brain import (
    CANCEL_WORDS,
    CHANGE_WORDS,
    CONFIRM_NO,
    CONFIRM_YES,
    LANG_SWITCH,
    NEXT_WORDS,
    Utterance,
    VoiceTurn,
    language_switch,
)
from services.voice.spoken import spoken_code, spoken_date, spoken_digits

PROTECTED = frozenset({"safety.emergency_advice", "safety.urgent_review_notice",
                       "safety.ai_unavailable_handoff"})  # fmt: skip
VOICE_STAFF_WORDS = STAFF_WORDS | {"اسٹاف", "سٹاف", "staff please", "staff, please",
                                   "operator please", "reception", "receptionist",
                                   "front desk"}  # fmt: skip
YES_EN = {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "continue", "english", "yes please",
          "ok please", "okay please", "yes ok", "yes okay", "yes yeah", "yes english",
          "english please", "yes continue", "continue please", "please continue"}  # fmt: skip
YES_UR = {"haan", "han", "ha", "ji", "jee", "ji haan", "jee haan", "haan ji", "theek hai", "ہاں",
          "جی", "جی ہاں", "ہاں جی", "ٹھیک ہے", "हाँ", "जी", "जी हाँ", "urdu", "اردو", "उर्दू",
          "haan urdu", "ji urdu", "jee urdu", "han ji", "ji han", "haan ji haan", "jee haan ji",
          "ji bilkul", "bilkul", "urdu please", "urdu mein", "ٹھیک", "جی بالکل", "بالکل", "جی اردو",
          "ہاں اردو", "اردو میں", "جی ٹھیک ہے", "हाँ जी", "ठीक है",
          # ADR 0041: Whisper writes a spoken "yes" / "ok" on a call in Urdu script
          "یس", "ییس", "یس پلیز", "جی یس", "اوکے", "او کے"}  # fmt: skip
NO_EN = {"no", "nope", "no thanks", "no thank you"}
NO_UR = {"nahi", "nahin", "nai", "ji nahi", "jee nahi", "نہیں", "جی نہیں", "नहीं", "जी नहीं",
         "نو", "نہیں جی", "nahi ji"}  # fmt: skip
KEYPAD_WORDS = {"keypad", "keypad menu", "buttons", "use the keypad", "کی پیڈ", "بٹن"}
STAFF_POLL_S = 0.3
HOLD_S = 1.5  # no reply by then: "one moment please"
GIVE_UP_S = 6.0  # still nothing: the call goes to staff
TYPED_MAX_CHARS = 300  # a typed caller turn on the browser call (ADR 0036)
STAFF_WAIT_S = 30.0  # staff did not take the call: keypad menu
HOLD_KEY = "voice.one_moment"
CONSENT_WAIT_S = 12.0  # silence after the disclosure before asking again (then: declined)
REPROMPT_S = 8.0  # caller silent this long after our last word: asked again (then keypad/staff)
MAX_SPEECH_S = 15.0  # an open "turn" with no final this long is treated as silence
STAFF_HOLD_EVERY_S = 10.0  # waiting for staff: hold message this often
STAFF_REPLY_HOLD_S = 8.0  # staff hold the call, caller spoke, no staff reply yet: hold message
STAFF_HOLD_KEY = "voice.staff_hold"
TICK_S = 0.1
# U-2 (owner call test 2026-12-24, ADR 0038 §7): after these a task is finished; the call then
# asks "Anything else?" (never the whole menu again).
TASK_DONE_KEYS = frozenset({"booking.appointment_confirmed", "voice.appointment_cancelled"})
# U-4 (ADR 0038 §10): a keyboard key or Space stops what we are saying, except these. The
# keypad keys already stop playback; both keep the protected set (emergency advice, urgent
# notice, AI-unavailable hand-off) playing, and the consent introduction is never cut (V-1).
INTERRUPT_KEPT = frozenset({"safety.emergency_advice"})  # ADR 0041: only this, for a key
# ADR 0041 §2: the opening's first sentence is never cut; after it any key stops playback, and
# 1 / 2 is explicit consent once that language's sentence has been heard.
INTRO_KEY = "voice.disclosure_intro"
CONSENT_MAX_S = 90.0  # after the first sentence: noise can not keep the consent question open
CONSENT_REASKS = 3  # unclear answers answered with the short question (then the timer decides)
EMERGENCY_QUIET_S = 60.0  # a silent call with an open emergency stays open: a prompt this often
# ADR 0041 §3: words that start in the last OVER_TAIL_S of our audio and go on for OVER_AFTER_S
# after it are the caller's turn (echo of our own audio stops when our audio stops).
OVER_TAIL_S = 1.5
OVER_AFTER_S = 0.8
OVER_ANSWER_S = 0.2  # enough for an expected short answer ("two", "the first one")
LOW_LOGPROB_EXPECTED = -1.5  # an expected answer is accepted down to this confidence
# E-5 (owner call test 2026-12-28): * replays the menu at once, with no model in the way. A held or
# hammered * within this time does not start the menu again.
STAR_AGAIN_S = 1.5
# ADR 0040 (owner 2026-12-24): interruption by KEY. By default the caller's voice (and noise, and
# our own echo) never stops the assistant: any keypad key, keyboard key or Space does (except
# the protected set and the consent introduction). "Let me interrupt by speaking" on /call turns
# spoken barge-in back on for that call ({"type": "barge_mode", "speech": true}); push-to-talk
# always interrupts (a deliberate press). CLINIC_VOICE_SPEECH_BARGE=1 makes "on" the default.
SPEECH_BARGE_DEFAULT = os.environ.get("CLINIC_VOICE_SPEECH_BARGE", "0") == "1"
# ADR 0040: the assistant never starts speaking while the caller is still speaking: a reply waits
# for the end of the caller's turn (their final), at most max_speech_s. The emergency advice and
# what is sent with it never wait.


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


def _adv(fn: Callable[..., Any], kw: dict[str, Any]) -> dict[str, Any]:
    """`advised` (S-1) goes only to brain methods that take it (older brains / fakes do not)."""
    if "advised" not in kw:
        return kw
    try:
        ok = "advised" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        ok = False
    return kw if ok else {k: v for k, v in kw.items() if k != "advised"}


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFC", text).strip().lower()
    t = re.sub(r"[.!?،۔؟,]+$", "", t).strip()
    return re.sub(r"\s+", " ", t)


def _once(text: str) -> str:
    """ "yes yes yes" -> "yes" (the same word repeated)."""
    words = text.split()
    return words[0] if words and len(set(words)) == 1 else text


def is_staff_request(text: str) -> bool:
    return _fold(text) in VOICE_STAFF_WORDS


def is_keypad_request(text: str) -> bool:
    return _fold(text) in KEYPAD_WORDS


# V-3: the closed answers a call accepts. A reply of 1-2 words is clear only if it is one of
# these (or contains a digit: identity answers, option numbers); anything else that short is
# "[unclear audio]" (noise fragments). FAQ one-word questions are listed so they still work.
FAQ_WORDS = {"fees", "fee", "timings", "timing", "hours", "opening hours", "location", "address",
             "where", "services", "preparation", "fees kitni hai", "timing kya hai", "فیس",
             "اوقات", "پتہ", "ٹائمنگ", "goodbye", "thanks bye", "khuda hafiz", "allah hafiz",
             "اللہ حافظ", "خدا حافظ", "book", "appointment", "book appointment", "cancel",
             "reschedule", "doctor", "help", "hello", "hi", "salam", "salaam",
             "assalam o alaikum", "assalamualaikum", "assalam alaikum", "السلام علیکم",
             "ہیلو", "سلام"}  # fmt: skip


def _known_answers() -> frozenset[str]:
    words: set[str] = set()
    for group in (YES_EN, YES_UR, NO_EN, NO_UR, KEYPAD_WORDS, VOICE_STAFF_WORDS, FAQ_WORDS,
                  CONFIRM_YES, CONFIRM_NO, NEXT_WORDS, CANCEL_WORDS, CHANGE_WORDS,
                  set(CHOICE_REPLIES), *LANG_SWITCH.values()):  # fmt: skip
        words |= {audio_config.fold(w) for w in group}
    return frozenset(w for w in words if w)


def consent_answer(text: str) -> tuple[bool, str] | None:
    """(given, language) for a closed list of whole answers; None = not understood (asked
    again). Free text is never consent."""
    t = _once(audio_config.fold(text))
    for words, answer in ((YES_EN, (True, "en")), (YES_UR, (True, "ur")),
                          (NO_EN, (False, "en")), (NO_UR, (False, "ur"))):  # fmt: skip
        if t in words:
            return answer
    return None


def _log_signals(ev: dict, reasons: tuple[str, ...]) -> None:
    """V-3: which Whisper confidence signals actually arrive from clinic-asr, per final.
    Numbers and codes only (scaled to integers for the log sanitiser), never the text."""

    def scaled(key: str, k: float) -> int | None:
        v = ev.get(key)
        return round(v * k) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    log_event(
        "voice.asr_final",
        avg_logprob_milli_count=scaled("avg_logprob", 1000),
        no_speech_permille_count=scaled("no_speech_prob", 1000),
        duration_ms=scaled("duration_s", 1000),
        rms_dbfs_count=scaled("rms_dbfs", 1),
        unclear_count=len(reasons),
        reason_code=(reasons[0] if reasons else "clear"),
    )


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
                 reprompt_s: float = REPROMPT_S, max_speech_s: float = MAX_SPEECH_S,
                 staff_hold_every_s: float = STAFF_HOLD_EVERY_S,
                 staff_reply_hold_s: float = STAFF_REPLY_HOLD_S, tick_s: float = TICK_S,
                 audio: dict[str, audio_config.LanguageAudio] | None = None,
                 asr_control: Callable[[dict], Awaitable[None]] | None = None,
                 bytes_per_s: int = 48_000, lead_s: float = 0.25,
                 show_heard: bool = False) -> None:  # fmt: skip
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
        # -- items 1-4 (ADR 0030) --
        self.reprompt_s, self.max_speech_s, self.tick_s = reprompt_s, max_speech_s, tick_s
        self.staff_hold_every_s, self.staff_reply_hold_s = staff_hold_every_s, staff_reply_hold_s
        self.audio = audio or audio_config.DEFAULTS
        self._asr_control = asr_control
        self._profile: tuple[str, str] | None = None  # (language, normal | barge) sent to ASR
        self.pending_keys: list[str] = []  # pressed during a protected message
        self._draining = False
        self._quiet_since = time.perf_counter()  # our last word or the caller's last input
        self._strikes = 0  # consecutive re-prompts without caller input
        self._speech_since: float | None = None  # a caller "turn" is open (speech_start)
        self.speech_barge = SPEECH_BARGE_DEFAULT  # ADR 0040: key-only barge-in by default
        self._star_at: float | None = None  # E-5: when * last started the menu
        self._spoken_over = False  # the open turn started while we spoke, not cut (key-only)
        self._caller_turn_open = False  # the caller started speaking while we were silent
        self._no_hold: set[str] = set()  # emergency batches: never held
        self._overlap = False  # the open turn started during a protected message
        # V-6 (2026-12-23): the open turn started in the first `barge_grace_ms` of our speaking
        self._grace_overlap = False
        # Push-to-talk (owner 2026-12-23, ADR 0036): optional; hands-free is the default. In
        # push-to-talk mode microphone audio reaches the ASR only while the caller holds.
        self.ptt = False
        self.ptt_held = False
        self._method_lock = asyncio.Lock()
        self._speaking_since: float | None = None  # first audio of the current speaking run
        self._tail_task: asyncio.Task | None = None  # barge profile kept for `barge_tail_ms`
        self._transferred_at: float | None = None
        self._staff_owed_since: float | None = None  # staff hold the call, caller spoke
        self._idle_task: asyncio.Task | None = None
        self.consented = False  # transcript consent given (models may see the caller's turns)
        # -- call / chat parity (owner 2026-12-22, ADR 0032) --
        self._known = _known_answers()
        # V-1: consent counts only after the caller has HEARD the consent question once (the
        # first disclosure played to its end); earlier keys and speech over it never consent.
        self._disclosure_heard = False
        self._intro_heard: set[str] = set()  # ADR 0041: languages of the first sentence heard
        self._consent_reasks = 0
        self._over_ended: float | None = None  # our audio ended while the caller was speaking
        self._speech_started: float | None = None  # start of the turn now being finished
        self.ended = asyncio.Event()  # the call is over: the voice service closes the line
        self._emergency_prompt: float | None = None  # last prompt on a silent emergency call
        self._goodbye: asyncio.Task | None = None
        # ADR 0041 §5 (dev only): what was heard and understood goes to the caller's own screen
        self.show_heard = show_heard
        self._heard_n = 0
        self._staff_waiting = False  # asked for staff, nobody joined yet (callback if hung up)
        self._emergency_transfer = False  # waiting for staff BECAUSE of an emergency
        self._keypad_reason: str | None = None
        # S-1 (owner 2026-12-22): advice already spoken for the CURRENT caller utterance (its
        # partials); handed to that utterance's final so it is not repeated, then cleared.
        self._utt_advised: set[str] = set()
        # U-3 (ADR 0038 §9): the caller's words so far end in a number / date / time word
        self._mid_number = False
        self._profile_was_digits = False
        # U-3: an identity answer too short to be complete: (text so far, when) until the rest
        self._digit_hold: tuple[str, float] | None = None

    # -- helpers ---------------------------------------------------------------------------------
    async def _brain(self, fn: Callable[..., Any], *args: Any, **kw: Any) -> Any:
        async with self._brain_lock:
            return await self._run_sync(fn, *args, **_adv(fn, kw))

    async def _rules(self, name: str, *args: Any, **kw: Any) -> Any:
        fn = getattr(self.rules_brain, name)
        async with self._rules_lock:
            return await self._run_sync(fn, *args, **_adv(fn, kw))

    async def feed(self, ev: dict) -> None:
        """Entry point for the live ASR stream: speech_start and partials are handled at once;
        finals are queued and handled in order by one worker (a final turn can take seconds)."""
        if ev.get("type") == "final":
            # The partials of this utterance were handled at once (in order): what they advised
            # goes with the final (one message = one advice, S-1).
            ev = {**ev, "_advised": frozenset(self._utt_advised)}
            self._utt_advised = set()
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
        """Marks that the emergency advice was spoken on this call (idle handling). Nothing is
        filtered any more (S-1, owner 2026-12-22, ADR 0030 §7 (a)): the brain gives the advice
        once per caller MESSAGE (partials + final of one utterance), and every later emergency
        message gets it again. Only an actual emergency template marks it (ADR 0030 §7)."""
        if any(u.template_key == "safety.emergency_advice" for u in utts):
            self.emergency_spoken = True
        return utts

    async def _speak_turn(self, turn: VoiceTurn, gen: int | None = None) -> None:
        """Speak a brain result. Emergency advice interrupts at once (nothing playing or queued
        may delay it; an emergency message already playing is not cut) and the call then goes
        to staff instead of staying with the assistant (ADR 0030 §7 (c), owner 2026-12-22)."""
        if turn.spoke_emergency:
            cur = self.current
            await self._cancel_playback(
                keep_protected=cur is not None and cur.template_key == "safety.emergency_advice"
            )
            self.gen += 1
            self.say(self._emergency(turn.utterances))
            await self.client.control({"type": "emergency"})
            await self._transfer_after_emergency()
        elif turn.utterances:
            self.say(turn.utterances, gen)

    async def _transfer_after_emergency(self) -> None:
        if self.state not in (State.ACTIVE, State.CONSENT):
            return  # already waiting for / with staff, or keypad / declined (their own paths)
        self.ident = None
        if self._consent_task is not None:
            self._consent_task.cancel()
        # The emergency advice and its hand-off offer already told the caller staff are coming;
        # nothing more is spoken now. Staff get the emergency-severity request; the waiting
        # state's hold messages and its 30 s keypad / callback fallback follow (ADR 0030 §2).
        if hasattr(self.rules_brain, "emergency_transfer"):
            await self._rules("emergency_transfer")
        await self._set_state(State.TRANSFERRED)
        self._staff_waiting = True
        self._emergency_transfer = True

    @property
    def listening_to_asr(self) -> bool:
        """Audio goes to ASR only while the call may be transcribed."""
        if self.state is State.KEYPAD:
            # V-4: the keypad menu after nobody took the call (or after silence) is not "AI
            # down": clear speech is still handled by the assistant.
            return self.consented and self._keypad_reason in ("staff_unavailable", "no_response")
        return self.state in (State.CONSENT, State.ACTIVE, State.TRANSFERRED, State.STAFF)

    @property
    def playing(self) -> bool:
        return self.current is not None or bool(self.queue)

    async def _set_state(self, s: State) -> None:
        if s is State.TRANSFERRED and self.state is not State.TRANSFERRED:
            self._transferred_at = time.perf_counter()
        if s is not State.STAFF:
            self._staff_owed_since = None
        self.state = s
        self._strikes = 0
        self._quiet_since = time.perf_counter()
        await self.client.control({"type": "state", "state": s.value})

    # -- output ----------------------------------------------------------------------------------
    def say(self, utts: list[Utterance], gen: int | None = None) -> None:
        g = self.gen if gen is None else gen
        if any(u.template_key in PROTECTED for u in utts):
            self._no_hold |= {u.message_id for u in utts}  # sent with the advice: never held
        for u in utts:
            if g != self.gen and u.template_key not in PROTECTED:
                continue  # a barge-in happened since this turn started: the reply is dropped
            self.queue.append((u, g))
            if u.template_key != HOLD_KEY:
                self._said_seq = self._turn_seq
        self._wake.set()

    async def _stop_by_key(self) -> list[str]:
        """A key stops everything except the emergency advice (ADR 0041 §2). Words the caller was
        already saying over us are then a normal turn."""
        dropped = await self._cancel_playback(keep_protected=True, kept=INTERRUPT_KEPT)
        if self._spoken_over and self._speech_since is not None:
            self._spoken_over = False
            self._caller_turn_open = True
        return dropped

    async def _cancel_playback(self, *, keep_protected: bool,
                               kept: frozenset[str] = PROTECTED) -> list[str]:  # fmt: skip
        """Stop what is playing (unless `kept` and keep_protected) and drop the queue."""
        dropped = [u.message_id for u, _ in self.queue
                   if not (keep_protected and u.template_key in kept)]  # fmt: skip
        self.queue = [(u, g) for u, g in self.queue
                      if keep_protected and u.template_key in kept]  # fmt: skip
        cur = self.current
        if cur is not None and not (keep_protected and cur.template_key in kept):
            dropped.append(cur.message_id)
            if self._play_task is not None:
                self._play_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._play_task
            self.current = None
            self._speaking_since = None  # what we say next starts a new speaking run
            await self.client.control({"type": "stop"})
        return dropped

    def _la(self) -> audio_config.LanguageAudio:
        return self.audio.get(self.language, self.audio["en"])

    def _cancel_tail(self) -> None:
        if self._tail_task is not None:
            self._tail_task.cancel()
            self._tail_task = None

    async def _normal_after_tail(self) -> None:
        """V-6: back to the caller's (normal) profile `barge_tail_ms` after our last audio, so
        the end of our own audio coming back (echo) is still judged by the barge profile."""
        self._cancel_tail()
        tail = self._la().barge_tail_ms / 1000
        if tail <= 0:
            await self._asr_profile("normal")
            return

        async def later() -> None:
            await asyncio.sleep(tail)
            if not self.playing and self.state is not State.ENDED:
                await self._asr_profile("normal")

        self._tail_task = asyncio.create_task(later())

    def _in_grace(self) -> bool:
        """V-6: we started speaking (after silence) less than `barge_grace_ms` ago."""
        since = self._speaking_since
        grace = self._la().barge_grace_ms / 1000
        return since is not None and grace > 0 and time.perf_counter() - since < grace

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
                if self._speaking_since is None:
                    self._speaking_since = now  # V-6: a speaking run starts (after silence)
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
            u, _ = self.queue[0]
            if (self._caller_turn_open and u.template_key not in PROTECTED
                    and u.message_id not in self._no_hold):  # fmt: skip
                await self._hold_for_caller()
                continue  # the queue may have changed (barge-in, emergency) while waiting
            self.queue.pop(0)
            self.current = u
            self._cancel_tail()
            await self._asr_profile("barge")  # only clear speech into the phone cuts us
            self._play_task = asyncio.create_task(self._play_one(u))
            try:
                await self._play_task
                if u.template_key == "voice.disclosure":
                    self._disclosure_heard = True  # V-1: the consent question was heard once
                elif u.template_key == INTRO_KEY:
                    self._intro_heard.add(u.language)
                    if u.language == "ur":  # the second language: the first sentence is over
                        self._disclosure_heard = True
            except asyncio.CancelledError:
                if self.state is State.ENDED:
                    raise
            except Exception:  # noqa: BLE001 - one utterance failed: carry on with the next
                await self.client.control({"type": "error", "code": "tts.failed"})
            finally:
                if self.current is u:
                    self.current = None
                self._play_task = None
                if self._speech_since is not None and self._spoken_over:
                    # ADR 0041 §3: the caller is speaking: what we say next waits for them
                    self._over_ended = time.perf_counter()
                    self._caller_turn_open = True
            if self.pending_keys and not self._protected_active():
                asyncio.create_task(self._drain_keys())  # noqa: RUF006 - held in the keys list
            if not self.queue:
                self._quiet_since = time.perf_counter()
                self._speaking_since = None
                await self._normal_after_tail()
                await self.client.control({"type": "listening"})

    async def _hold_for_caller(self) -> None:
        """ADR 0040: the caller is still speaking: our reply waits for the end of their turn
        (their final), at most max_speech_s from its start; an emergency batch never waits."""
        t0 = time.perf_counter()
        started = self._speech_since or t0
        while (self._caller_turn_open and self.state is not State.ENDED
               and time.perf_counter() - started < self.max_speech_s
               and not any(u.template_key in PROTECTED or u.message_id in self._no_hold
                           for u, _ in self.queue)):  # fmt: skip
            await asyncio.sleep(0.05)
        self._caller_turn_open = False
        with contextlib.suppress(Exception):
            await self._rules("event", "reply_held",
                              ms=round((time.perf_counter() - t0) * 1000, 1))  # fmt: skip

    async def set_speech_barge(self, on: bool) -> None:
        """ADR 0040: the caller's "Let me interrupt by speaking" switch (this call only)."""
        self.speech_barge = bool(on)
        with contextlib.suppress(Exception):
            await self._rules("event", "barge_mode", speech=self.speech_barge)

    # -- call lifecycle --------------------------------------------------------------------------
    async def start(self) -> None:
        self._player = asyncio.create_task(self.player())
        self._idle_task = asyncio.create_task(self._idle_loop())
        await self.client.control({"type": "state", "state": self.state.value})
        if self.show_heard:
            await self.client.control({"type": "heard_available"})
        self.say(await self._brain(self.brain.disclosure))
        if hasattr(self.brain, "consent_question"):
            self.say(await self._brain(self.brain.consent_question))
        self._arm_consent_timer()
        if self.staff_poll_s and hasattr(self.rules_brain, "staff_poll"):
            self._seen_id = await self._rules("last_message_id")
            self._watcher = asyncio.create_task(self._watch_staff())

    def _arm_consent_timer(self) -> None:
        if self._consent_task is not None:
            self._consent_task.cancel()
        self._consent_task = asyncio.create_task(self._consent_timer())

    async def _consent_timer(self) -> None:
        """Silence for consent_wait_s after our last word and the caller's last words. ADR 0041:
        it never runs out while the caller is speaking (bounded: steady noise is not an answer)."""
        quiet, latest = time.perf_counter(), None
        while True:
            await asyncio.sleep(0.05)
            now = time.perf_counter()
            if self.playing:
                quiet = now
            elif latest is None:
                latest = now + CONSENT_MAX_S
            speaking = self._speech_since is not None and now - self._speech_since < (
                self.max_speech_s)  # fmt: skip
            if speaking and (latest is None or now < latest):
                quiet = now
            if now - quiet >= self.consent_wait_s:
                break
        if self.state is not State.CONSENT:
            return
        self._consent_asks += 1
        if self._consent_asks < 2:
            await self._ask_consent()
            self._arm_consent_timer()
            return
        self.say(await self._brain(self.brain.consent_timeout, self.language))
        await self._set_state(State.DECLINED)

    async def _ask_consent(self) -> None:
        """The consent question again (not the first sentence, which was heard)."""
        utts: list[Utterance] = []
        if self._disclosure_heard and hasattr(self.brain, "consent_question"):
            utts = await self._brain(self.brain.consent_question)
        self.say(utts or await self._brain(self.brain.disclosure))

    async def _consent_unclear(self) -> None:
        """An answer to the consent question that was not a clear yes / no: the short question
        again, a few times at most; noise and unclear speech never consent."""
        if (self.state is not State.CONSENT or self.playing or not self._disclosure_heard
                or self._consent_reasks >= CONSENT_REASKS):  # fmt: skip
            return
        self._consent_reasks += 1
        if hasattr(self.brain, "consent_reask"):
            self.say(await self._brain(self.brain.consent_reask))
        else:
            self.say(await self._brain(self.brain.repeat, self.language))

    async def _end_silent_call(self) -> None:
        """ADR 0041: silent after a retry: one callback-queue entry, goodbye, the line closes. Any
        key or word during the goodbye keeps the call."""
        if self.ended.is_set() or (self._goodbye is not None and not self._goodbye.done()):
            return
        self.say(await self._rules("silent_goodbye", self.language))
        strikes = self._strikes

        async def close() -> None:
            while self.playing:
                await asyncio.sleep(0.05)
            if self._strikes != strikes or self.state is State.ENDED or (
                    self._speech_since is not None):  # fmt: skip
                return
            self._staff_waiting = False  # the queue entry is made
            await self.client.control({"type": "state", "state": State.ENDED.value})
            self.ended.set()  # the voice service closes the line and calls `end()`

        self._goodbye = asyncio.create_task(close())

    async def end(self) -> None:
        self.ended.set()
        if self.state is State.ENDED:
            return
        with contextlib.suppress(Exception):
            await self._rules("event", "call_ended", state=self.state.value)
        st = self.state
        waiting = st is State.TRANSFERRED or (self._staff_waiting and st is not State.STAFF)
        if waiting and hasattr(self.rules_brain, "staff_missed"):
            with contextlib.suppress(Exception):  # hung up before staff took it: call back
                await self._rules("staff_missed", "voice.hung_up_waiting")
        self.state = State.ENDED
        for t in (self._consent_task, self._play_task, self._player, self._final_worker,
                  self._watcher, self._idle_task, self._tail_task, self._goodbye,
                  *self._watchdogs):  # fmt: skip
            if t is not None:
                t.cancel()
        self._wake.set()

    # -- inputs ----------------------------------------------------------------------------------
    async def on_key(self, digit: str) -> None:
        """A key is never lost (owner item 1): 0 = staff at once in every state; any other key
        acts at once, or after the protected message that is playing."""
        if self.state is State.ENDED:
            return
        self._caller_input()
        if digit == "0":
            await self._staff("key")  # 0 = staff in EVERY state (H13-C5)
            return
        if self._protected_active():
            self.pending_keys.append(digit)  # acted on as soon as the protected message ends
            return
        await self._handle_key(digit)

    async def on_interrupt(self, source: str = "keyboard") -> None:
        """U-4: a keyboard key or Space (not a keypad digit) stops what we are saying at once,
        except the emergency advice (INTERRUPT_KEPT) and the opening's first sentence (V-1)."""
        if self.state is State.ENDED or not self.playing:
            return
        if self.state is State.CONSENT and not self._disclosure_heard:
            return
        self._caller_input()
        t0 = time.perf_counter()
        dropped = await self._stop_by_key()
        if dropped:
            self.gen += 1
        await self._rules("event", "key_interrupt", source=source if source in (
            "keyboard", "space", "button") else "other", cancelled=len(dropped),
            stop_ms=round((time.perf_counter() - t0) * 1000, 2))  # fmt: skip

    def _protected_active(self) -> bool:
        """What a key has to wait for (ADR 0041: only the emergency advice)."""
        cur = self.current is not None and self.current.template_key in INTERRUPT_KEPT
        return cur or any(u.template_key in INTERRUPT_KEPT for u, _ in self.queue)

    async def _drain_keys(self) -> None:
        if self._draining:
            return
        self._draining = True
        try:
            while self.pending_keys and not self._protected_active():
                if self.state is State.ENDED:
                    return
                await self._handle_key(self.pending_keys.pop(0))
        finally:
            self._draining = False

    async def _handle_key(self, digit: str) -> None:
        """The next prompt for a key in each state (always one: no key is silent)."""
        st = self.state
        if st is State.CONSENT:
            own = {"1": "en", "2": "ur"}.get(digit)
            if not self._disclosure_heard and own not in self._intro_heard:
                # V-1: pressed before the consent question was heard to its end: never consent.
                # The disclosure keeps playing (it is the prompt); the key is recorded.
                await self._rules("event", "consent_early_key", method="key")
                return
            if digit in ("1", "2"):
                await self._consent(True, "key", "en" if digit == "1" else "ur")
            elif self.playing and digit != "*":
                await self.on_interrupt("button")  # any other key just stops us; then we listen
            else:
                await self._stop_by_key()
                await self._ask_consent()
                self._arm_consent_timer()
            return
        if st in (State.KEYPAD, State.DECLINED) and self.ident is not None:
            await self._stop_by_key()
            self.say(await self._rules("identity_prompt", self.ident["step"], self.language))
            return
        if digit == "*" and self.ident is None and st in (
                State.ACTIVE, State.KEYPAD, State.DECLINED):  # fmt: skip
            if await self._replay_menu():
                return
        if st in (State.KEYPAD, State.DECLINED) and hasattr(self.brain, "key_noai"):
            # ADR 0032: keypad bookings without the AI (scheduling engine directly, no model).
            self._arm_watchdog()
            await self._stop_by_key()
            self.gen += 1
            gen = self.gen
            turn: VoiceTurn = await self._brain(self.brain.key_noai, digit, self.language)
            if turn.pending is not None and gen == self.gen:
                self.ident = {"step": "id", "id": None, "pending": turn.pending}
            await self._after_turn(turn)
            await self._speak_turn(turn, gen)
            return
        if st in (State.KEYPAD, State.DECLINED):
            self._arm_watchdog()
            if digit in ("1", "2"):
                await self._stop_by_key()
                self.say(await self._rules("keypad_choice", "book" if digit == "1" else "change",
                                           self.language))  # fmt: skip
            else:
                await self._stop_by_key()
                self.say(await self._rules("keypad_menu", self.language))
            return
        if st is State.TRANSFERRED:
            await self._stop_by_key()
            self.say(await self._rules("staff_hold", self.language))
            return
        if st is State.STAFF:
            # Staff hold the call: the AI says nothing; the key shows in the staff transcript and
            # the staff-reply hold message covers the wait (no dead air).
            if hasattr(self.rules_brain, "staff_key"):
                await self._rules("staff_key", digit)
            self._staff_owed_since = time.perf_counter()
            return
        if st is State.ACTIVE:
            self._arm_watchdog()
            if self.ident is not None:
                # A single key is not an identity answer: the step's prompt again (type the
                # digits in the entry field, or say them).
                await self._stop_by_key()
                self.say(await self._brain(self.brain.identity_prompt, self.ident["step"],
                                           self.language))  # fmt: skip
                return
            await self._stop_by_key()
            self.gen += 1
            async with self._input_method("key"):
                await self._final_turn(digit, typed=True)  # a keypad digit = a constrained reply

    async def _replay_menu(self) -> bool:
        """E-5: * plays the menu of this state (the AI's, or the keypad menu without it) from the
        rules brain: no model call and no wait for a turn in flight, whose late reply is dropped.
        It used to wait for the classifier and guard B on a fixed text, and each further press
        dropped the menu being fetched, so only "one moment please" was heard."""
        active = self.state is State.ACTIVE
        if active and not hasattr(self.rules_brain, "menu_replay"):
            return False
        now = time.perf_counter()
        if self.playing and self._star_at is not None and now - self._star_at < STAR_AGAIN_S:
            return True  # the same press, held or repeated: the menu has just started
        self._star_at = now
        self._arm_watchdog()
        await self._stop_by_key()
        self.gen += 1
        gen = self.gen
        self.say(await self._rules("menu_replay" if active else "keypad_menu", self.language), gen)
        return True

    async def on_digits(self, value: str) -> None:
        """Typed digit entry (screen) for an identity step: MRN / phone, DDMMYYYY, the code."""
        if self.state not in (State.ACTIVE, State.KEYPAD, State.DECLINED) or self.ident is None:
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

    @contextlib.asynccontextmanager
    async def _input_method(self, method: str) -> AsyncIterator[None]:
        """The patient line stored during this turn is marked `method` (staff see "typed" /
        "key"). One at a time, so a key and a typed turn never mislabel each other."""
        async with self._method_lock:
            brains = list({id(b): b for b in (self.brain, self.rules_brain)}.values())
            for b in brains:
                if hasattr(b, "input_method"):
                    b.input_method = method
            try:
                yield
            finally:
                for b in brains:
                    if hasattr(b, "input_method"):
                        b.input_method = None

    # -- push-to-talk and typed turns (browser call; owner decision 2026-12-23, ADR 0036) --------
    def accepts_audio(self) -> bool:
        """Microphone audio goes on to the ASR: always hands-free; in push-to-talk mode only
        while the caller holds (outside the hold the microphone is ignored)."""
        return not self.ptt or self.ptt_held

    async def set_ptt(self, on: bool) -> int:
        """Switch push-to-talk on / off (audited). Returns ms of silence the caller of this
        method must feed the ASR to close a turn that was open when the mode changed."""
        if self.state is State.ENDED or on == self.ptt:
            return 0
        self.ptt = on
        held, self.ptt_held = self.ptt_held, False
        with contextlib.suppress(Exception):
            await self._rules("event", "ptt_mode", on=on)
        return self.release_silence_ms() if (on or held) else 0

    async def ptt_press(self) -> None:
        """Press: stop the assistant at once (barge-in; a protected message is never cut, as
        with hands-free speech) and open the microphone."""
        if self.state is State.ENDED or not self.ptt or self.ptt_held:
            return
        self.ptt_held = True
        self._caller_input()
        await self._barge_in({"type": "speech_start", "ptt": True})

    async def ptt_release(self) -> int:
        """Release: the turn ends. Returns ms of silence to feed the ASR so its end-of-turn
        detector closes the utterance now (the ASR stream protocol is unchanged)."""
        if not self.ptt_held:
            return 0
        self.ptt_held = False
        return self.release_silence_ms()

    def release_silence_ms(self) -> int:
        """The current language's end-of-turn silence plus a margin."""
        return int(self._la().vad.silence_ms) + 160

    async def on_text(self, value: str) -> None:
        """ "Type instead" (browser call only; a phone line has only keypad tones): a caller turn
        through the same pipeline as a clear spoken final, queued with the finals so turns stay
        in order. Not before consent, after a decline or with the AI down (the keypad and the
        front-desk paths stay)."""
        text = " ".join(str(value).split())[:TYPED_MAX_CHARS]
        if not text or self.state is State.ENDED or not self.listening_to_asr:
            return
        # In CONSENT a typed "yes" / "no" is handled like a spoken one (V-1 still applies).
        await self._rules("event", "typed_turn", chars=len(text), state=self.state.value)
        if self.state is not State.CONSENT:
            await self._cancel_playback(keep_protected=True)  # like a key: stop and listen
            self.gen += 1
        self._finals.put_nowait({"type": "final", "text": text, "_typed": True,
                                 "_advised": frozenset()})  # fmt: skip
        if self._final_worker is None:
            self._final_worker = asyncio.create_task(self._finals_loop())

    async def keypad_mode(self, reason: str) -> None:
        """Switch to the keypad menu (ASR down mid-call, AI down, or the caller chose it)."""
        self.keypad = True
        self._keypad_reason = reason
        self.ident = None
        if reason == "staff_unavailable":
            self._staff_waiting = False  # the callback-queue entry is made now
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
        if method == "key":
            await self._stop_by_key()
        else:
            await self._cancel_playback(keep_protected=True)
        self.gen += 1
        self.pending_keys.clear()
        # Rules brain: a model turn in flight never delays the transfer (owner item 5).
        self.say(await self._rules("request_staff", method, self.language))
        if self.state not in (State.DECLINED, State.STAFF):
            await self._set_state(State.TRANSFERRED)
            self._staff_waiting = True
            self._emergency_transfer = False
        self._monitor("I would like to speak to a member of staff.")

    async def _consent(self, given: bool, method: str, language: str) -> None:
        if self._consent_task is not None:
            self._consent_task.cancel()
        self.language = language
        self.consented = given
        if self.rules_brain is not self.brain and hasattr(self.rules_brain, "set_language"):
            await self._rules("set_language", language)  # V-7: both brains keep the call's
        await self._cancel_playback(keep_protected=True)
        self._profile = None  # the chosen language's profile from now on
        await self._asr_profile("normal")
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
        self._speech_since = t0
        self._over_ended = None
        self._utt_advised = set()  # a new caller utterance starts
        if not self.playing:
            self._overlap = self._grace_overlap = self._spoken_over = False
            self._caller_turn_open = True  # ADR 0040: replies wait for this turn's end
            return
        if self.state is State.CONSENT:
            # V-1: speech over the disclosure is never consent (it may be our own audio): the
            # disclosure is not cut and the utterance is "[unclear audio]" (never acted on).
            self._overlap = True
            return
        protected = self.current is not None and self.current.template_key in PROTECTED
        # Speech over a protected message is not cut and is never a normal turn (item 4).
        self._overlap = protected
        self._grace_overlap = False
        self._spoken_over = False
        if not protected and not self.speech_barge and not (ev.get("ptt") or self.ptt_held):
            # ADR 0040: key-only barge-in (the default). Voice, noise and echo never cut us; what
            # was said over us is "[unclear audio]" (never acted on; the rules run on it and the
            # classifier and guard B see it in the background, as for the V-6 grace window).
            self._spoken_over = True
            return
        if not protected and self._in_grace() and not (ev.get("ptt") or self.ptt_held):
            # V-6: speech that starts in the first second of our speaking does not cut it (echo
            # onset, the browser's echo canceller re-converging); "[unclear audio]", never acted
            # on, the rules still run. Key 0 still reaches staff at any time.
            self._grace_overlap = True
            await self._rules("event", "barge_in", stop_ms=0.0, cancelled=0,
                              protected_kept=False, grace_kept=True)  # fmt: skip
            return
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
        mid = audio_config.ends_mid_number(text)
        if mid != self._mid_number:
            self._mid_number = mid
            await self._refresh_profile()  # clinic-asr applies it to the open utterance
        t0 = time.perf_counter()
        turn: VoiceTurn = await self._rules("partial", text, self.language,
                                            advised=frozenset(self._utt_advised))  # fmt: skip
        self._utt_advised |= set(turn.advised)
        if turn.spoke_emergency:
            self._t_interrupt = t0  # interrupt NOW: nothing may delay the emergency template
        await self._speak_turn(turn)

    async def _unclear(self, text: str, reasons: tuple[str, ...],
                       advised: frozenset[str] = frozenset()) -> VoiceTurn:  # fmt: skip
        """Rules on an unclear final; outside consent it is also recorded for staff, greyed out
        as "[unclear audio]" (never shown to the patient, never acted on)."""
        if self.state is not State.CONSENT and hasattr(self.rules_brain, "unclear"):
            turn: VoiceTurn = await self._rules("unclear", text, self.language, list(reasons),
                                                advised=advised)  # fmt: skip
            await self._speak_turn(turn)
            return turn
        return await self._rules_only(text, advised)

    def _monitor(self, text: str, advised: frozenset[str] = frozenset()) -> None:
        """Owner item 8: classifier + guard B on a caller turn that took a no-model path (key 0,
        "staff", talking to staff). Background, main brain; can only raise. Not before consent,
        after a decline, or when the AI is unavailable (keypad mode)."""
        if self.keypad or not self.consented or self.state in (State.DECLINED, State.ENDED):
            return
        if not hasattr(self.brain, "monitor"):
            return

        async def run() -> None:
            try:
                turn: VoiceTurn = await self._brain(self.brain.monitor, text, self.language,
                                                    advised=advised)  # fmt: skip
            except Exception:  # noqa: BLE001 - the brain records the failure as a red flag
                return
            await self._speak_turn(turn)

        t = asyncio.create_task(run())
        self._watchdogs.add(t)
        t.add_done_callback(self._watchdogs.discard)

    async def _rules_only(self, text: str, advised: frozenset[str] = frozenset()) -> VoiceTurn:
        turn: VoiceTurn = await self._rules("partial", text, self.language, advised=advised)
        await self._speak_turn(turn)
        return turn

    def unclear_reasons(self, ev: dict) -> tuple[str, ...]:
        q = self.audio.get(self.language, self.audio["en"]).quality
        reasons = audio_config.suspect_reasons(ev, q, self._known)
        if self._overlap:
            reasons = (*reasons, "over_protected_audio")
        if self._grace_overlap:
            reasons = (*reasons, "barge_grace")
        if self._spoken_over:
            reasons = (*reasons, "spoken_over")
        return reasons

    async def _final(self, ev: dict) -> None:
        text = ev.get("text") or ""
        advised: frozenset[str] = ev.get("_advised") or frozenset()
        self._speech_started, self._speech_since = self._speech_since, None
        self._caller_turn_open = False
        if self._mid_number:
            self._mid_number = False
            await self._refresh_profile()
        if ev.get("_typed"):
            # Typed on the browser call (ADR 0036): no audio, so no audio-quality checks; it
            # goes through the same routing as a clear final (rules, classifier, guard B, intent,
            # constrained answers) and the stored line is marked typed.
            self._overlap = self._grace_overlap = self._spoken_over = False
            await self._show(text)
            async with self._input_method("typed"):
                await self._route_final(text, advised, "typed")
            return
        reasons = await self._own_turn(self.unclear_reasons(ev), text, ev)
        if "short_fragment" in reasons and self.state is State.CONSENT and (
                consent_answer(text) is not None):  # fmt: skip
            reasons = tuple(r for r in reasons if r != "short_fragment")
        if "short_fragment" in reasons and text.strip():
            # R-1 / R-2 (ADR 0036): an expected short answer to the question on the line ("one",
            # "the first one", "change", "ji haan" ...) is an answer, not noise. Only this one
            # reason is lifted; confidence, no-speech, over-protected and grace-window reasons
            # stay, and the red-flag rules run on every final either way.
            expects = getattr(self.brain, "expects", None)
            ok = False
            if callable(expects):
                try:
                    ok = bool(await self._brain(expects, text))
                except Exception:  # noqa: BLE001 - unknown = keep the protection
                    ok = False
            if ok:
                reasons = tuple(r for r in reasons if r != "short_fragment")
        over = self._overlap or self._grace_overlap or self._spoken_over
        self._overlap = self._grace_overlap = self._spoken_over = False
        _log_signals(ev, reasons)
        await self._show(text, reasons)
        if reasons and self.state is State.CONSENT:
            # rules only (nothing stored); why it was not used is recorded: codes and numbers
            turn = await self._unclear(text, reasons, advised) if text.strip() else None
            await self._rules("event", "asr_suspect", state="consent", reasons=list(reasons)[:8],
                              **{k: ev[k] for k in ("avg_logprob", "no_speech_prob", "duration_s",
                                                    "rms_dbfs")
                                 if isinstance(ev.get(k), (int, float))})  # fmt: skip
            if text.strip() and not over and not (turn and turn.emergency):
                await self._consent_unclear()
            return
        if reasons:
            # H01-C10 / item 4: "[unclear audio]": never acted on (no intent, consent, identity,
            # keypad or staff word); the rules run (they may only raise), staff see the row
            # greyed out, and the caller is asked again.
            if not text.strip():
                if self.state is State.ACTIVE and self.ident is None:
                    self._caller_input()
                    await self._say_missed("")
                return
            turn = await self._unclear(text, reasons, advised)
            if set(reasons) <= {"barge_grace", "spoken_over"} and not turn.emergency:
                # V-6: clear audio, held back only because of WHEN it started (it may be the
                # caller): the classifier and guard B see it too (background, can only raise).
                self._monitor(text, advised | turn.advised)
            # V-6: speech over the start of our own prompt is not answered with "please repeat"
            # (we have just asked; the idle re-prompt covers a caller who then stays silent).
            if not turn.emergency and not {"barge_grace", "spoken_over"} & set(reasons) \
                    and self.state not in (
                    State.STAFF, State.TRANSFERRED, State.KEYPAD):  # fmt: skip
                self._caller_input()
                await self._say_missed(text)
            return
        await self._route_final(text, advised)

    async def _own_turn(self, reasons: tuple[str, ...], text: str, ev: dict) -> tuple[str, ...]:
        """ADR 0041 §3-4: reasons that do not hold for the caller's own clear words.
        - spoken_over: they started at the end of our audio and went on after it;
        - low_confidence: exactly an answer this step expects (never a read-back's yes)."""
        if self.state is not State.ACTIVE or not text.strip() or not reasons:
            return reasons
        expected = False
        fn = getattr(self.brain, "expects_choice", None)
        if callable(fn) and {"spoken_over", "low_confidence"} & set(reasons):
            with contextlib.suppress(Exception):  # unknown = keep the protection
                expected = bool(await self._brain(fn, text))
        started, ended = self._speech_started, self._over_ended
        if "spoken_over" in reasons and started is not None and ended is not None:
            la = self._la()
            silence = min(la.vad.silence_ms, la.barge.silence_ms) / 1000  # end-of-turn wait
            after = time.perf_counter() - silence - ended
            need = OVER_ANSWER_S if expected else OVER_AFTER_S
            if started >= ended - OVER_TAIL_S and after >= need:
                reasons = tuple(r for r in reasons if r != "spoken_over")
        alp = ev.get("avg_logprob")
        if ("low_confidence" in reasons and expected and isinstance(alp, (int, float))
                and alp >= LOW_LOGPROB_EXPECTED):  # fmt: skip
            reasons = tuple(r for r in reasons if r != "low_confidence")
        return reasons

    async def _say_missed(self, text: str) -> None:
        """ADR 0041 §4: general once, then specific, then this step's keypad options. During an
        identity step: that step's own question."""
        if self.ident is not None and self.state is State.ACTIVE:
            self.say(await self._brain(self.brain.identity_prompt, self.ident["step"],
                                       self.language))  # fmt: skip
        elif self.state is State.ACTIVE and hasattr(self.brain, "misheard"):
            self.say(await self._brain(self.brain.misheard, text, self.language))
        else:
            self.say(await self._brain(self.brain.repeat, self.language))

    async def _show(self, text: str, reasons: tuple[str, ...] = (), *,
                    understood: dict | None = None) -> None:  # fmt: skip
        """/call test panel (never in production): sent to this caller's own browser only, never
        logged or stored. An answer during an identity step is not shown."""
        if not self.show_heard:
            return
        if understood is None:
            if not text.strip():
                return
            self._heard_n += 1
            if self.ident is not None:
                text = "[identity answer]"
            else:
                text = re.sub(r"\d(?:[\s-]?\d){4,}", "[number]", text)
            msg: dict[str, Any] = {"text": text[:TYPED_MAX_CHARS], "unclear": list(reasons)}
        else:
            msg = {"understood": understood}
        with contextlib.suppress(Exception):
            await self.client.control({"type": "heard", "n": self._heard_n, **msg})

    async def _route_final(self, text: str, advised: frozenset[str],
                           method: str = "speech") -> None:  # fmt: skip
        """A clear caller turn (spoken, or typed on the browser call) in the call's state."""
        self._caller_input()
        if is_staff_request(text):
            turn = await self._rules(
                "partial", text, self.language, advised=advised
            )  # rules still run
            await self._speak_turn(turn)
            if not turn.spoke_emergency:  # (an emergency already transferred the call)
                await self._staff(method)
            return
        if self.state is State.CONSENT:
            turn = await self._rules_only(text, advised)  # rules, nothing stored
            if turn.emergency:
                return
            ans = consent_answer(text)
            if ans is not None and ans[0] and not self._disclosure_heard:
                # V-1: before the question was heard, "yes" is never consent ("no" still
                # declines at once: the safe direction, no AI and no transcript).
                await self._rules("event", "consent_early_key", method=method)
                return
            if ans is not None:
                await self._show(text, understood={"intent": "consent_yes" if ans[0]
                                                   else "consent_no"})  # fmt: skip
                await self._consent(ans[0], method, ans[1])
            else:
                await self._consent_unclear()
            return
        if self.state is State.KEYPAD:
            # V-4: clear speech in the keypad menu (nobody took the call / silence): back to
            # the assistant; a staff request already made stays in the queue.
            self.keypad = False
            self._keypad_reason = None
            await self._set_state(State.ACTIVE)
        if self.state is State.TRANSFERRED and not self._emergency_transfer:
            # V-4: nobody has joined yet: the assistant keeps handling clear requests; the
            # staff request stays in the Live queue (and goes on the callback list if the
            # caller hangs up before staff join).
            await self._set_state(State.ACTIVE)
        if self.state in (State.TRANSFERRED, State.STAFF):
            turn = await self._rules(
                "listen", text, advised=advised
            )  # transcript for staff + rules
            await self._speak_turn(turn)
            if self.state is State.STAFF:
                self._staff_owed_since = time.perf_counter()
            # classifier + guard B: continuous red-flag monitoring (no repeat of this advice)
            self._monitor(text, advised | turn.advised)
            return
        if is_keypad_request(text):
            await self._rules("partial", text, self.language, advised=advised)
            await self.keypad_mode("caller_choice")
            return
        lang = language_switch(text)
        if lang is not None and hasattr(self.brain, "switch_language"):
            turn = await self._rules("partial", text, self.language, advised=advised)
            if turn.emergency:
                return
            self.say(await self._brain(self.brain.switch_language, lang))
            await self._adopt_language(lang)
            return
        self._arm_watchdog()
        if self.ident is not None:
            await self._identity_final(text, advised)
            return
        await self._final_turn(text, advised=advised)

    # -- no silence ------------------------------------------------------------------------------
    def _arm_watchdog(self) -> None:
        self._turn_seq += 1
        t = asyncio.create_task(self._watchdog(self._turn_seq, time.perf_counter()))
        self._watchdogs.add(t)
        t.add_done_callback(self._watchdogs.discard)

    def _replied(self, seq: int, t0: float) -> bool:
        """Something other than the hold was queued for this turn, or the caller moved on."""
        waiting = (State.ACTIVE, State.KEYPAD, State.DECLINED)
        return seq != self._turn_seq or self.state not in waiting or self._said_seq >= seq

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
        await self._set_state(State.TRANSFERRED)  # the idle loop takes over (hold, keypad)

    # -- no dead air in any waiting state (owner item 2) -----------------------------------------
    def _caller_input(self) -> None:
        self._quiet_since = time.perf_counter()
        self._strikes = 0

    async def _refresh_profile(self) -> None:
        """U-3: while the caller has the floor, the normal or the digits profile, as needed."""
        if self._profile is not None and self._profile[1] in ("normal", "digits"):
            await self._asr_profile("normal")

    async def _idle_loop(self) -> None:
        while self.state is not State.ENDED:
            await asyncio.sleep(self.tick_s)
            try:
                await self._refresh_profile()
                await self._digit_hold_due()
                await self._idle_tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - next tick; key 0 still reaches staff
                await self.client.control({"type": "error", "code": "idle.failed"})

    def _turn_open(self) -> bool:
        return any(not t.done() for t in self._watchdogs) and self._said_seq < self._turn_seq

    async def _idle_tick(self) -> None:
        now = time.perf_counter()
        st = self.state
        if st in (State.CONSENT, State.ENDED) or self.playing or self._turn_open():
            return
        if self._speech_since is not None:
            if now - self._speech_since < self.max_speech_s:
                return  # the caller is talking
            self._speech_since = None  # a "turn" that never ended: treated as silence
            self._caller_turn_open = False
        if st is State.TRANSFERRED:
            if self._transferred_at is not None and now - self._transferred_at >= self.staff_wait_s:
                await self.keypad_mode("staff_unavailable")  # + callback-queue entry
                return
            if now - self._quiet_since >= self.staff_hold_every_s:
                self._quiet_since = now
                self.say(await self._rules("staff_hold", self.language))
            return
        if st is State.STAFF:
            owed = self._staff_owed_since
            if owed is not None and now - owed >= self.staff_reply_hold_s:
                self._staff_owed_since = None
                self.say(await self._rules("staff_hold", self.language))
            return
        if self._digit_hold is not None or now - self._quiet_since < self.reprompt_s:
            return  # (U-3: a held identity answer is used after its own wait)
        if (self.emergency_spoken or self._emergency_transfer) and st is not State.ACTIVE and (
                self._emergency_prompt is not None
                and now - self._emergency_prompt < EMERGENCY_QUIET_S):  # fmt: skip
            return
        self._quiet_since = now
        self._strikes += 1
        await self._rules("event", "reprompt", state=st.value, strike=self._strikes)
        if st is State.ACTIVE and self.emergency_spoken:
            # Silent after the emergency advice: straight to staff (the alert keeps emergency
            # severity), never "sorry, I did not catch that" (ADR 0030 §7).
            await self._staff("no_response")
        elif self._emergency_transfer or self.emergency_spoken:
            # ADR 0041: a call with an emergency is never ended by us; staff were asked already
            self._emergency_prompt = now
            self.say(await self._rules("keypad_menu", self.language))
        elif st is State.ACTIVE:
            if self._strikes == 1:
                # U-2: "Are you still there?", never the whole menu (the question on the line
                # stays open); the brain falls back to "please say it again" until approved
                name = "still_there" if hasattr(self.rules_brain, "still_there") else "repeat"
                self.say(await self._rules(name, self.language))
            else:
                await self.keypad_mode("no_response")
        elif not hasattr(self.rules_brain, "silent_goodbye"):
            await (self._staff("no_response") if self._strikes > 1 else self._retry_silent())
        elif self._strikes == 1 and self._keypad_reason != "no_response":
            await self._retry_silent()  # one short retry ...
        else:
            await self._end_silent_call()  # ... then one queue entry and goodbye

    async def _retry_silent(self) -> None:
        name = "still_there" if hasattr(self.rules_brain, "still_there") else "keypad_menu"
        self.say(await self._rules(name, self.language))

    async def _asr_profile(self, mode: str) -> None:
        """Tell clinic-asr which endpointer profile to use (per language; barge while we speak).
        Sent only on change; a failure leaves the previous profile (never stops the call)."""
        if self._asr_control is None or not self.listening_to_asr:
            return
        if mode == "normal" and (self.ident is not None or self._mid_number):
            mode = "digits"  # U-3: longer end-of-turn silence while digits / a date are given
        want = (self.language, mode)
        if self._profile == want:
            return
        la = self._la()
        prof = la.barge if mode == "barge" else la.digits_profile() if mode == "digits" else la.vad
        mode = "normal" if mode == "digits" else mode  # clinic-asr knows normal / barge
        try:
            await self._asr_control({"type": "vad", "mode": mode, **prof.params()})
            self._profile = want
            if want[1] == "digits" or (self._profile_was_digits and want[1] == "normal"):
                await self._rules("event", "end_of_turn_profile", mode=want[1],
                                  silence_ms=prof.silence_ms)  # fmt: skip
            self._profile_was_digits = want[1] == "digits"
        except Exception:  # noqa: BLE001
            self._profile = None

    # -- identity steps --------------------------------------------------------------------------
    async def _identity_final(self, text: str, advised: frozenset[str] = frozenset()) -> None:
        assert self.ident is not None  # noqa: S101
        step = self.ident["step"]
        parse = {"id": spoken_digits, "dob": spoken_date, "code": spoken_code}[step]
        held, self._digit_hold = self._digit_hold, None
        whole = f"{held[0]} {text}" if held else text
        value = parse(whole)
        more = _incomplete(step, whole, value)
        if value is None and not more:
            # Not an identity answer: leave the identity flow; the full pipeline handles it.
            self.ident = None
            await self._final_turn(text, advised=advised)
            return
        turn = await self._rules_only(text, advised)  # closed-form answer: rules only (§2.1)
        if turn.emergency:
            self.ident = None
            return
        if more:
            # U-3: never end a turn in the middle of a digit sequence: wait for the rest
            self._digit_hold = (whole, time.perf_counter())
            self._said_seq = self._turn_seq  # waiting for the rest: no "one moment", no timeout
            await self._rules("event", "digit_hold", step=step)
            return
        await self._brain(self.brain.identity_heard, step)
        await self._identity_value(step, value)

    async def _digit_hold_due(self) -> None:
        """A held identity answer with nothing more after `digit_hold_ms`: used as it is (the
        verifier judges it), or the step's question again if it is not an answer at all."""
        held = self._digit_hold
        if held is None or self._speech_since is not None:
            return
        if time.perf_counter() - held[1] < self._la().digit_hold_ms / 1000:
            return
        self._digit_hold = None
        if self.ident is None or self.state is State.ENDED:
            return
        step = self.ident["step"]
        value = {"id": spoken_digits, "dob": spoken_date, "code": spoken_code}[step](held[0])
        if value is None:
            self.say(await self._brain(self.brain.identity_prompt, step, self.language))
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

    async def _final_turn(self, text: str, *, typed: bool = False,
                          advised: frozenset[str] = frozenset()) -> None:  # fmt: skip
        gen = self.gen
        self._t_final = time.perf_counter()
        turn: VoiceTurn = await self._brain(self.brain.final, text, advised=advised)
        self._t_brain = time.perf_counter()
        if turn.pending is not None and gen == self.gen:
            self.ident = {"step": "id", "id": None, "pending": turn.pending}
        if self.show_heard and not typed:
            got = getattr(self.brain, "last_understood", None) or {}
            await self._show(text, understood={"action": turn.action, **got})
        await self._after_turn(turn)
        await self._speak_turn(turn, gen)
        await self._task_done(turn, gen)

    async def _task_done(self, turn: VoiceTurn, gen: int) -> None:
        """U-2: a finished booking or cancellation is followed by "Anything else? ... press *
        to hear the options again" (not by the whole menu)."""
        utts = getattr(turn, "utterances", None) or []
        if (gen != self.gen or self.state is not State.ACTIVE or not utts or turn.emergency
                or utts[-1].template_key not in TASK_DONE_KEYS
                or not hasattr(self.brain, "anything_else")):  # fmt: skip
            return
        self.say(await self._brain(self.brain.anything_else, self.language), gen)

    async def _after_turn(self, turn: VoiceTurn) -> None:
        action = getattr(turn, "action", "") or ""
        if action.startswith("language:"):
            await self._adopt_language(action.split(":", 1)[1])

    async def _adopt_language(self, lang: str) -> None:
        """The caller switched language (spoken or key 8): replies, prompts and the ASR profile
        follow from now on."""
        if lang not in ("en", "ur") or lang == self.language:
            return
        self.language = lang
        if self.rules_brain is not self.brain and hasattr(self.rules_brain, "set_language"):
            await self._rules("set_language", lang)
        self._profile = None
        await self._asr_profile("normal")


def _incomplete(step: str, text: str, value: Any) -> bool:  # noqa: ANN401
    """U-3: an identity answer that is not complete yet (the caller is still giving it)."""
    if value is None:
        return audio_config.ends_mid_number(text)
    if step == "code":
        return len(value) < 6
    if step == "id":
        # fewer than 4 digits, or a mobile number still being read out (03.. / 92.., < 10
        # digits); an MRN such as 000101 is complete (a held answer is used after
        # digit_hold_ms anyway)
        return len(value) < 4 or (value.startswith(("03", "92")) and len(value) < 10)
    return False
