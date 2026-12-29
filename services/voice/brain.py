"""The voice call's brain: the SAME turn engine as the patient chat, on the `voice` channel
(Phase 7 part 2, ADR 0026).

`VoiceBrain` is `ChatEngine` with `channel = "voice"`: the same red-flag rules ∪ classifier v5,
guard B v3, intent, constrained replies, intake and decision A/B logic, the same latch rebuilt
from the escalation rows, the same ONE outbound gate. The differences are only in what is said:

- Screen templates map to spoken ones (`VOICE_KEYS`): "choose below" becomes one free time read
  out (`voice.slot_offered`, date and time minted from the slot row), the menu is the spoken menu.
- Identity by voice (item 6): booking an offered time and anything about the caller's own
  appointments need a verified caller. The brain asks for the MRN or registered phone number,
  then the date of birth, then the one-time code sent by SMS to the REGISTERED phone (the same
  `IdentityVerifier` as the web: same answer whether or not the details matched, 3 failures
  lock, every attempt audited without identifiers). Identifiers and codes are never stored as
  transcript (a placeholder row is). Once verified, the conversation is bound to the patient
  and booking / reading / cancelling / changing the next appointment is self-service.
- Keypad menu (item 7): "1 book, 2 cancel or change, 0 staff" -> callback queue / transfer, with
  no AI and no transcript (works with ASR or the models down, or consent declined).
- The gate renders the TTS form on voice (Devanagari for Urdu). The voice transport records the
  message exactly like chat (patient_messages + transcript, after the gate passed it) and
  queues an `Utterance` for the speaker: template key, approved version and content hash, the
  gate-rendered TTS text and the slot values cut out of that same text. Nothing else can be
  spoken: the speaker only plays utterances, and utterances are only created by this transport,
  which runs only after the gate passed the message (rule 1).
- The voice model wrappers use the voice timeouts (2 s safety calls, 1 s queue wait, H18-C5).
- Partial transcripts run the red-flag RULES only (`partial()`, ADR 0018 §1), and act at once:
  an emergency on a partial sends the emergency template and the hand-off offer through the gate
  and alerts staff before the caller has finished speaking (H01-C1).
- Call events (disclosure, consent, language, staff request, barge-in, emergency interrupt) go to
  `clinic.voice_call_events` (append-only, codes only) and the audit log.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from services.api.log import log_event
from services.chat.engine import (
    APPT_INTENT_ACTION,
    NEXT_REPLIES,
    SPECIALTY_DB,
    URGENT_VERIFY,
    ChatEngine,
    ChatOutbound,
    Conversation,
    TurnResult,
    _ChatTransport,
    _down_verdict,
    _DownClassifier,
    free_slots,
    local_day_bounds,
)
from services.frontdesk.scheduling import Actor, Scheduler, SchedulingError
from services.intake import flow
from services.safety.escalation import EscalationOutcome
from services.safety.gate import SessionContext
from services.safety.identity import IdentityVerifier
from services.safety.pg import PgPatientDirectory, PgSystemData
from services.safety.ports import AuditEntry
from services.safety.provenance import (
    PatientText,
    ProvenanceError,
    appointment_slots,
    config_slot,
    formulary_drug_slot,
    provider_slots,
    slot_offer_slots,
    slot_time_slots,
)
from services.safety.redflag.engine import Route
from services.speech.drugnames.transcript import annotate as drug_annotate
from services.speech.drugnames.transcript import readback_candidate
from services.speech.template_audio import split_form
from services.voice.audio_config import fold

VOICE_KEYS = {
    "chat.welcome": "voice.disclosure",
    "chat.menu": "voice.menu",
    "chat.no_slots": "voice.no_slots",
    "chat.verify_needed": "voice.verify_handoff",
    "chat.appointments_listed": "voice.verify_handoff",
    "chat.transfer_requested": "voice.transfer",
    "chat.staff_joined": "voice.staff_joined",
    "chat.ai_resumed": "voice.ai_resumed",
    "chat.urgent_verify_for_same_day": "voice.urgent_verify_for_same_day",  # T-15
    "chat.intake_offer": "voice.intake_offer",
    "chat.no_appointment": "voice.no_appointment",
    "chat.appointment_cancelled": "voice.appointment_cancelled",
    "chat.cancel_confirm": "voice.cancel_confirm",
    "chat.change_confirm": "voice.change_confirm",
    "chat.appointment_chosen": "voice.appointment_chosen",  # C-c (ADR 0038 §3)
    # ADR 0040: understanding (out of scope, abuse, clarifying questions)
    "chat.out_of_scope": "voice.out_of_scope",
    "chat.abuse_warning": "voice.abuse_warning",
    "chat.clarify_day": "voice.clarify_day",
    "chat.clarify_option": "voice.clarify_option",
    "chat.clarify_doctor": "voice.clarify_doctor",
}
# Alerts that put the call on the callback queue (services.frontdesk.api.CALLBACK_KINDS).
CALLBACK_ALERTS = ("voice_staff_unavailable", "voice_callback_request", "voice_booking_help")
EVENT_KINDS = frozenset({
    "call_started", "disclosure_played", "consent_given", "consent_declined", "consent_timeout",
    "language_chosen", "staff_requested", "barge_in", "emergency_interrupt", "asr_suspect",
    "tts_fallback", "call_ended", "keypad_mode", "keypad_choice", "identity_step",
    "identity_verified", "identity_locked", "staff_spoken", "asr_down", "turn_hold",
    "turn_timeout", "reprompt", "staff_hold", "staff_key", "consent_early_key",
    "ptt_mode", "typed_turn", "menu_repeat", "still_there", "digit_hold", "key_interrupt",
    "end_of_turn_profile", "barge_mode", "reply_held", "asr_prompt", "silent_end",
})  # fmt: skip
STAFF_HOLD_KEY = "voice.staff_hold"
# ADR 0041: the opening is a short first sentence, then the consent question.
OPENING_KEYS = ("voice.disclosure_intro", "voice.consent_question")
# "Did you say Friday?": one fixed text per day / kind of doctor (no slots, nothing echoed).
HEARD_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# Read-backs that commit something: a doubtful "yes" is asked again, never taken (H12-C4).
COMMIT_OFFERS = frozenset({"confirm", "cancel_confirm", "change_confirm", "drug_readback"})
# Staff quick replies (ADR 0031 §9, on calls ADR 0032 §7): the same closed list as
# services.staff_messages.quick_replies.QUICK_REPLY_KEYS (a test keeps them equal).
QUICK_REPLY_KEYS = ("staff.quick.call_shortly", "staff.quick.please_hold")
# Owner item 8 (ADR 0030 §6): the option text of a constrained reply is shared with chat since
# ADR 0031 (services.chat.engine.OPTION_TEXT / option_text, re-exported here).
from services.chat.engine import OPTION_TEXT, option_text  # noqa: E402, F401
from services.voice import choices  # noqa: E402

# Synthetic MRN scheme (dev/test data: SYN-000101). A spoken / typed MRN is its digits; the
# clinic's prefix and width come from the deployment (CLINIC_MRN_PREFIX / _DIGITS).
MRN_PREFIX = os.environ.get("CLINIC_MRN_PREFIX", "SYN-")
MRN_DIGITS = int(os.environ.get("CLINIC_MRN_DIGITS", "6"))
CANCEL_WORDS = {"cancel", "cancel it", "cancel please", "2", "۲", "mansookh", "mansookh karein",
                "cancel karein", "cancel kar dein", "منسوخ", "منسوخ کریں", "کینسل",
                "کینسل کریں"}  # fmt: skip
CHANGE_WORDS = {"change", "change it", "reschedule", "1", "۱", "badal dein", "tabdeel",
                "change karein", "تبدیل", "تبدیل کریں", "بدل دیں"}  # fmt: skip
# -- call / chat parity (owner 2026-12-22, ADR 0032) -------------------------------------------
SLOT_PAGE = 3  # free times read out at a time ("say next for more")
SLOT_CHOICE_KEYS = ("voice.slot_choice_1", "voice.slot_choice_2", "voice.slot_choice_3")
# K-2 (owner call test, ADR 0039 §8): booking by KEYPAD first offers the kind of doctor, then the
# next days with free times, as numbered choices (max 3 at a time, 9 for more). Fixed-text menus;
# the days are read from free schedule slots. Until every one of these templates is approved,
# key 1 offers the free times straight away (the earlier behaviour).
SPEC_MENU_PAGES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("voice.specialty_menu_1", ("general_practice", "internal_medicine", "paediatrics")),
    ("voice.specialty_menu_3", ("ent", "ophthalmology", "orthopaedics")),  # ADR 0041 §1
    ("voice.specialty_menu_2", ("gynaecology", "cardiology", "dermatology")),  # "9 = the first"
)
# Menus added after K-2: left out of the pages until approved (the others keep working).
SPEC_MENU_LATER = frozenset({"voice.specialty_menu_3"})
DAY_CHOICE_KEYS = ("voice.day_choice_1", "voice.day_choice_2", "voice.day_choice_3")
KEYPAD_CHOICE_KEYS = (*(k for k, _ in SPEC_MENU_PAGES), *DAY_CHOICE_KEYS, "voice.days_choose")
DAY_PAGE = 3
DAY_HORIZON = 21  # days ahead searched for free times
APPT_CHOICE_KEYS = ("voice.appt_choice_1", "voice.appt_choice_2", "voice.appt_choice_3")  # U-1
NEAREST_DAYS = 7  # nothing free on the day asked for: the nearest free times within a week
# ADR 0040: "subah / dopahar / shaam" (clinic-local hours, [from, to))
PARTS = {"morning": (None, 12), "afternoon": (12, 16), "evening": (16, None)}
NEXT_WORDS = frozenset({"next", "next please", "more", "more times", "other times", "9",
                        "agla", "agle", "aur", "aur time", "aur waqt", "mazeed", "اگلا", "اگلے",
                        "اور", "مزید", "اور وقت", "अगला", "और"})  # fmt: skip
CONFIRM_YES = frozenset({"1", "yes", "yeah", "yep", "ok", "okay", "sure", "yes please",
                         "confirm", "book it", "haan", "han", "haan ji", "ji", "jee", "ji haan",
                         "jee haan", "theek hai", "bilkul", "zaroor", "ہاں", "جی", "جی ہاں",
                         "ہاں جی", "ٹھیک ہے", "بالکل", "हाँ", "जी", "जी हाँ"})  # fmt: skip
CONFIRM_NO = frozenset({"2", "no", "nope", "no thanks", "nahi", "nahin", "nai", "ji nahi",
                        "jee nahi", "نہیں", "جی نہیں", "नहीं", "जी नहीं"})  # fmt: skip
# A key that answers no offered question is a keypad-menu choice, never text for the intent
# model (V-2): 1 book, 2 my appointment, 8 the other language; any other key re-asks.
MENU_KEYS = {"1": "book", "2": "appointments", "8": "language"}
LANG_SWITCH = {
    "ur": frozenset({"urdu please", "urdu mein", "urdu mein baat karein", "urdu mein baat karo",
                     "urdu me baat karein", "urdu mein bolein", "urdu mein bolo",
                     "speak urdu", "speak in urdu", "in urdu", "اردو میں", "اردو میں بات کریں",
                     "اردو میں بولیں", "اردو میں بات کرو", "उर्दू में", "उर्दू में बात करें"}),
    "en": frozenset({"english please", "in english", "speak english", "speak in english",
                     "english mein", "english mein baat karein", "angrezi mein",
                     "angrezi mein baat karein", "انگریزی میں", "انگریزی میں بات کریں",
                     "انگلش میں بات کریں", "अंग्रेज़ी में"}),
}  # fmt: skip


def language_switch(text: str) -> str | None:
    """ "Urdu mein baat karein" / "English please" (the whole reply): the language to switch to."""
    t = fold(text)
    for lang, words in LANG_SWITCH.items():
        if t in {fold(w) for w in words}:
            return lang
    return None


def heard_value(text: str, today: dt.date) -> tuple[str, str, str] | None:
    """(template key, field, value) for the ONE day or kind of doctor in unclear words."""
    from services.chat.specialty_words import specialties_in  # noqa: PLC0415
    from services.intake.when import parse_when, relative_day, weekday_in  # noqa: PLC0415

    specs = specialties_in(text)
    if len(specs) == 1:
        code = next(iter(specs))
        return f"voice.heard_spec_{code}", "specialty", code
    if specs:
        return None
    day = parse_when(text, today).date
    if day is None:
        return None
    rel, wd = relative_day(text), weekday_in(text)
    if rel in (0, 1) and wd is None and day == today + dt.timedelta(days=rel):
        return f"voice.heard_day_{('today', 'tomorrow')[rel]}", "date", day.isoformat()
    if rel is None and wd is not None and day.weekday() == wd:
        return f"voice.heard_day_{HEARD_DAYS[wd]}", "date", day.isoformat()
    return None  # another kind of date ("the 28th"): asked by "which day did you mean?"


def _key(text: str) -> str | None:
    t = (flow.normalise_reply(text) or "").strip()
    return t if len(t) == 1 and t.isdigit() else None


# U-2 (owner call test 2026-12-24, ADR 0038 §7): the full menu plays ONCE per call (after
# consent); only * or one of these words (the WHOLE reply) plays it again.
REPEAT_WORDS = frozenset({"*", "star", "repeat", "repeat please", "menu", "the menu", "options",
                          "the options", "repeat the options", "dobara", "dubara", "dobara bataein",
                          "دوبارہ", "دوبارہ بتائیں", "مینو", "آپشنز", "दोबारा", "मेन्यू"})  # fmt: skip


def repeat_request(text: str) -> bool:
    raw = (text or "").strip()
    return raw == "*" or (flow.normalise_reply(text) or "").strip().rstrip(".!?") in REPEAT_WORDS


# Reading / cancelling / changing the next appointment by voice (verified callers only): the PHI
# template `voice.appointment_next` (owner decision 2026-12-08: H12-C3 administrative slots only).
# False = a verified caller's own-appointment request goes to staff with the appointment id.
APPOINTMENT_SELF_SERVICE = True
_VLOCK = threading.Lock()
_VERIFIER: IdentityVerifier | None = None


def identifier(digits: str) -> tuple[str | None, str | None]:
    """(mrn, phone) from the spoken / typed digits: 10+ digits = a phone number (Pakistani
    national 03xx... or 92... -> E.164 +92..., as registered), 4-8 = an MRN."""
    if len(digits) >= 10:
        if digits.startswith("0") and len(digits) == 11:
            return None, "+92" + digits[1:]
        return None, "+" + digits
    if 4 <= len(digits) <= 8:
        return f"{MRN_PREFIX}{digits.zfill(MRN_DIGITS)}", None
    return None, None


def _verifier(out: ChatOutbound) -> IdentityVerifier:
    """One verifier per clinic-voice process (lockouts span calls), bound to this call's
    adapters. The OTP goes out on `sms` (mock outbox, never spoken); `identity.locked` on
    `voice` is spoken through the voice transport like every other gate-passed message."""
    global _VERIFIER
    if _VERIFIER is None:
        _VERIFIER = IdentityVerifier(PgPatientDirectory(out.conn), out.sender, out.audit,
                                     out.alerts, out.config)  # fmt: skip
    v = _VERIFIER
    v.directory, v.sender, v.audit, v.alerts = (PgPatientDirectory(out.conn), out.sender,
                                                out.audit, out.alerts)  # fmt: skip
    return v


def reset_verifier_for_tests() -> None:
    global _VERIFIER
    with _VLOCK:
        _VERIFIER = None


_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


@dataclass(frozen=True)
class Utterance:
    """One gate-passed patient message to speak."""

    message_id: str
    template_key: str
    language: str  # en | ur
    text: str  # the gate-rendered TTS form (what the runtime fallback speaks)
    version: int | None = None  # approved version (cached template audio needs it)
    content_sha256: str | None = None
    slots: dict[str, str] = field(default_factory=dict)  # slot name -> TTS text (from `text`)


def extract_slots(tts_form: str, rendered: str) -> dict[str, str] | None:
    """Cut the slot values out of the gate-rendered text, using the approved TTS form's static
    segments as anchors. None if the text does not have exactly the form's shape (the speaker
    then speaks the whole rendered text at runtime)."""
    parts = split_form(tts_form)
    rx, names = r"\s*", []
    for kind, value in parts:
        if kind == "text":
            rx += r"\s*".join(re.escape(w) for w in value.split()) + r"\s*"
        else:
            rx += r"(.+?)\s*"
            names.append(value)
    m = re.fullmatch(rx, rendered, re.S)
    if m is None:
        return None
    return {n: v.strip() for n, v in zip(names, m.groups(), strict=True)}


class VoiceOutbound(ChatOutbound):
    """ChatOutbound whose voice transport also queues an Utterance for the speaker."""

    def __init__(self, conn: psycopg.Connection, conversation_id: uuid.UUID) -> None:
        self.spoken: list[Utterance] = []
        super().__init__(conn, conversation_id, channel="voice")

    def transport_for(self, channel: str) -> _ChatTransport:
        return _VoiceTransport(self, channel)


class _VoiceTransport(_ChatTransport):
    owner: VoiceOutbound

    def deliver(self, recipient: str, text: str, *, message_id: str) -> None:
        key = self.owner._pending[message_id].template_key
        super().deliver(recipient, text, message_id=message_id)  # recorded first, then spoken
        lang = "ur" if _DEVANAGARI.search(text) else "en"
        version = sha = None
        slots: dict[str, str] = {}
        try:
            t, approval = self.owner.gate.registry.current(key)
            if approval.content_sha256 == t.content_sha256 and lang in t.forms:
                cut = extract_slots(t.forms[lang].tts, text)
                if cut is not None:
                    version, sha, slots = t.version, t.content_sha256, cut
        except Exception:  # noqa: BLE001 - no cache plan: the speaker speaks `text` at runtime
            log_event("voice.utterance_plan_failed", reason_code=key)
        self.owner.spoken.append(Utterance(message_id, key, lang, text, version, sha, slots))


@dataclass
class VoiceTurn:
    utterances: list[Utterance]
    route: str
    action: str
    emergency: bool = False  # the latch is at EMERGENCY (raised now or before)
    raised_emergency: bool = False  # this call raised it to EMERGENCY
    pending: tuple[str, dict] | None = None  # identity needed first: what to do once verified
    # S-1 (owner 2026-12-22): advice given for this caller utterance so far ("emergency",
    # "urgent"); the orchestrator carries it from the partials to the final of one utterance.
    advised: frozenset[str] = frozenset()

    @property
    def spoke_emergency(self) -> bool:
        """This batch carries the emergency advice (or its approved fallback)."""
        keys = {u.template_key for u in self.utterances}
        return "safety.emergency_advice" in keys or (
            "emergency" in self.advised and "safety.ai_unavailable_handoff" in keys
        )


class VoiceBrain(ChatEngine):
    channel = "voice"

    _pending_identity: tuple[str, dict] | None = None
    # Advice given by this brain's partials for the current utterance, used when the caller does
    # not pass `advised` (direct use). The orchestrator always passes it (two brains share it).
    _utt_mem: frozenset[str] = frozenset()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._memory: dict[str, str] = {}  # U-6: day / specialty / doctor said on this call
        self._appt_action: str | None = None  # U-1: cancel / change asked for (identity first)
        self._misses = 0  # ADR 0041: turns in a row that were not understood
        self._missed = False
        self._denied: set[str] = set()  # "Did you say X?" answered no: not asked again
        self.last_understood: dict[str, str] | None = None  # /call test panel (dev only)

    def make_outbound(self, conn: psycopg.Connection, conv: Conversation) -> VoiceOutbound:
        return VoiceOutbound(conn, conv.id)

    def template_for(self, key: str) -> str:
        return VOICE_KEYS.get(key, key)

    # -- what the speaker gets ------------------------------------------------------------------
    def take_spoken(self) -> list[Utterance]:
        out, self.out.spoken[:] = list(self.out.spoken), []
        return out

    def _latch(self) -> Route:
        return self._ctx(self.conv.language).latch.route

    def _turn_language(self, text: str) -> str:
        """V-7 (owner call 2026-12-23): a call STAYS in the language the caller chose (consent
        1 / 2, key 8, "Urdu mein baat karein" / "English please"). One utterance that is (or is
        transcribed as) the other language never switches the replies; chat keeps per-message
        detection (ADR 0023 §2 step 1)."""
        return self.conv.language if self.conv.language in ("en", "ur") else "en"

    # -- call events (append-only, codes only) --------------------------------------------------
    def event(self, kind: str, **detail: Any) -> None:
        if kind not in EVENT_KINDS:
            raise ValueError(kind)
        self.conn.execute(
            "INSERT INTO clinic.voice_call_events (conversation_id, kind, detail) "
            "VALUES (%s, %s, %s)",
            (self.conv.id, kind, Jsonb(detail)),
        )
        if kind in ("consent_given", "consent_declined", "consent_timeout", "staff_requested",
                    "emergency_interrupt", "call_started", "call_ended",
                    "turn_timeout"):  # fmt: skip
            self.out.audit.write(
                AuditEntry(
                    actor_type="service",
                    actor_id="voice.call",
                    action=f"voice.{kind}",
                    entity_type="chat_conversation",
                    entity_id=str(self.conv.id),
                    patient_id=self.conv.patient_id,
                    details=detail,
                )
            )

    # -- call opening -------------------------------------------------------------------------
    def disclosure(self) -> list[Utterance]:
        """The opening, in English then Urdu. ADR 0041: the short first sentence (AI, not a
        doctor, transcribed); `consent_question` follows. Until both are approved: the one long
        disclosure (which contains the question)."""
        if self._templates_ready(OPENING_KEYS):
            for lang in ("en", "ur"):
                self.send(OPENING_KEYS[0], lang)
            self.event("disclosure_played")
            return self.take_spoken()
        for lang in ("en", "ur"):
            if not self.send("voice.disclosure", lang).allowed:
                self.handoff(lang, "voice.disclosure_blocked")
                break
        self.event("disclosure_played")
        return self.take_spoken()

    def consent_question(self) -> list[Utterance]:
        """Consent and language choice, in English then Urdu; [] until approved (the long
        disclosure asked it)."""
        if not self._templates_ready(OPENING_KEYS):
            return []
        for lang in ("en", "ur"):
            self.send(OPENING_KEYS[1], lang)
        return self.take_spoken()

    def consent_reask(self) -> list[Utterance]:
        """The answer was not clear: the short question again (until approved: "say it again")."""
        for lang in ("en", "ur"):
            if not self.send("voice.consent_reask", lang).allowed:
                self.send("voice.repeat", lang)
        return self.take_spoken()

    def consent(self, given: bool, method: str, language: str, *,
                keypad: bool = False) -> list[Utterance]:  # fmt: skip
        self.event("consent_given" if given else "consent_declined", method=method,
                   language=language)  # fmt: skip
        if language in ("en", "ur"):
            self.conv.language = language  # V-7: the call's language from now on
        if given:
            self.event("language_chosen", language=language, method=method)
            if keypad:
                return self.keypad_menu(language)
            self._reply("chat.menu", language, TurnResult())
        else:
            # No AI and no transcript on this call; the keypad menu and staff stay (rule 1).
            self.alert("voice_consent_declined", "review", ("voice.consent_declined",))
            self.send("voice.consent_declined", language)
            self.send("voice.keypad_menu", language)
        return self.take_spoken()

    def consent_timeout(self, language: str) -> list[Utterance]:
        self.event("consent_timeout")
        self.alert("voice_consent_declined", "review", ("voice.consent_timeout",))
        self.send("voice.consent_declined", language)
        self.send("voice.keypad_menu", language)
        return self.take_spoken()

    # -- keypad menu (no AI, no transcript): 1 book, 2 cancel / change, 0 staff ----------------
    def keypad_menu(self, language: str, reason: str | None = None) -> list[Utterance]:
        if reason:
            self.event("keypad_mode", reason=reason)
        if reason == "staff_unavailable":
            self.staff_missed("voice.staff_unavailable")
        if not self.send("voice.keypad_menu", language).allowed:
            self.handoff(language, "chat.blocked.voice.keypad_menu")
        return self.take_spoken()

    def keypad_choice(self, choice: str, language: str) -> list[Utterance]:
        """Callback queue: the front desk calls back about a booking or a change (non-AI)."""
        if choice not in ("book", "change"):
            raise ValueError(choice)
        self.event("keypad_choice", choice=choice)
        self.alert("voice_callback_request", "review", (f"voice.keypad.{choice}",))
        if not self.send("voice.keypad_callback", language).allowed:
            self.handoff(language, "chat.blocked.voice.keypad_callback")
        return self.take_spoken()

    # -- any time: key 0 or "staff" -----------------------------------------------------------
    def request_staff(self, method: str, language: str) -> list[Utterance]:
        """Always honoured, in every state. An open emergency keeps its severity on the alert.
        ADR 0041: one staff request per call; a new one only if it is now an emergency, or staff
        have handled the call since."""
        latch = self._latch()
        sev = "emergency" if latch >= Route.EMERGENCY else "review"
        again = self._alerted(("voice_staff_requested",), sev, since_mode_change=True)
        self.event("staff_requested", method=method, **({"repeat": True} if again else {}))
        if not again:
            self.alert("voice_staff_requested", sev, ("voice.staff_requested",))
        self.send("voice.transfer", language)
        return self.take_spoken()

    def emergency_transfer(self) -> None:
        """After the emergency advice the call goes to staff (ADR 0030 §7 (c), owner
        2026-12-22): a staff request with emergency severity (Live queue "waiting"); nothing is
        spoken here (the advice and hand-off offer were)."""
        self.event("staff_requested", method="emergency")
        self.alert("voice_staff_requested", "emergency", ("voice.emergency_transfer",))

    # -- partial transcript: rules only, act at once --------------------------------------------
    def partial(self, text: str, language: str,
                advised: frozenset[str] | None = None) -> VoiceTurn:  # fmt: skip
        ctx = self._ctx(language)
        ctx.advised |= set(self._utt_mem if advised is None else advised)
        before = ctx.latch.route
        out: EscalationOutcome = self._escalation().process_turn(PatientText(text), ctx,
                                                                 partial=True)  # fmt: skip
        after = ctx.latch.route
        raised = after >= Route.EMERGENCY > before
        if raised:
            self.event("emergency_interrupt", escalation_id=out.escalation_id,
                       alerts=list(out.alerts)[:8])  # fmt: skip
        if advised is None:
            self._utt_mem = frozenset(ctx.advised)
        return VoiceTurn(self.take_spoken(), after.name.lower(), "partial",
                         after >= Route.EMERGENCY, raised,
                         advised=frozenset(ctx.advised))  # fmt: skip

    # -- final transcript: the full chat pipeline -----------------------------------------------
    def final(self, text: str, advised: frozenset[str] | None = None) -> VoiceTurn:
        before = self._latch()
        self._pending_identity = None
        pre = self._utt_mem if advised is None else advised
        self._utt_mem = frozenset()
        self._turn_text = text
        self._missed = False
        self.last_understood = None
        res = self.turn(text, advised=frozenset(pre))
        if not self._missed:
            self._misses = 0
        after = self._latch()
        pending, self._pending_identity = self._pending_identity, None
        return VoiceTurn(self.take_spoken(), res.route, res.action, after >= Route.EMERGENCY,
                         after >= Route.EMERGENCY > before,
                         pending if res.action == "identity_needed" else None,
                         frozenset(getattr(self, "_turn_ctx_advised", ())))  # fmt: skip

    # -- no silence (owner decision 2026-12-08, ADR 0026 §11) -----------------------------------
    def hold(self, language: str) -> list[Utterance]:
        """No reply 1.5 s after the caller's turn: a short approved "one moment please"."""
        self.event("turn_hold")
        self.send("voice.one_moment", language)
        return self.take_spoken()

    def turn_timeout(self, language: str) -> list[Utterance]:
        """Still no reply ~6 s after the turn: the call goes to staff (audited); an open
        emergency keeps its severity on the alert."""
        latch = self._latch()
        self.event("turn_timeout")
        sev = "emergency" if latch >= Route.EMERGENCY else "review"
        self.alert("voice_turn_timeout", sev, ("voice.turn_timeout",))
        if not self.send("voice.transfer", language).allowed:
            self.handoff(language, "chat.blocked.voice.transfer")
        return self.take_spoken()

    def staff_missed(self, code: str) -> None:
        """Staff could not take the call (nobody within the wait, or the caller hung up while
        waiting): it goes on the callback queue (owner item 6); an open emergency keeps its
        severity."""
        sev = "emergency" if self._latch() >= Route.EMERGENCY else "review"
        if not self._alerted(CALLBACK_ALERTS, sev):  # ADR 0041: one queue entry per call
            self.alert("voice_staff_unavailable", sev, (code,))

    def _alerted(self, kinds: tuple[str, ...], severity: str, *,
                 since_mode_change: bool = False) -> bool:  # fmt: skip
        """This call already has an alert of these kinds, at least as severe."""
        return bool(self.conn.execute(
            "SELECT EXISTS (SELECT 1 FROM clinic.staff_alerts a WHERE a.session_ref_sha256 = %s "
            "AND a.kind = ANY(%s) AND (%s <> 'emergency' OR a.severity = 'emergency') "
            "AND (NOT %s OR a.created_at > COALESCE((SELECT max(x.created_at) FROM "
            "clinic.chat_mode_events x WHERE x.conversation_id = %s), '-infinity'::timestamptz)))",
            (hashlib.sha256(self.conv.ref.encode()).hexdigest(), list(kinds), severity,
             since_mode_change, self.conv.id),
        ).fetchone()[0])  # fmt: skip

    def silent_goodbye(self, language: str) -> list[Utterance]:
        """ADR 0041: nobody has spoken or pressed a key after a retry: one callback-queue entry,
        a polite goodbye, and the orchestrator ends the call."""
        self.event("silent_end")
        self.staff_missed("voice.no_response")
        if not self.send("voice.silent_goodbye", language).allowed:
            self.send("voice.keypad_callback", language)  # approved: "staff will call you back"
        return self.take_spoken()

    def staff_hold(self, language: str) -> list[Utterance]:
        """Waiting for staff (or for a staff reply): a short approved hold message. Until
        `voice.staff_hold` is approved the gate refuses it and the approved transfer message is
        spoken instead (never silence, never an unapproved text)."""
        self.event("staff_hold")
        if (
            self._last_key() in (STAFF_HOLD_KEY, "voice.staff_hold_short")
            and self.send("voice.staff_hold_short", language).allowed
        ):
            return self.take_spoken()  # U-5: the repeated hold is short
        if not self.send(STAFF_HOLD_KEY, language).allowed:
            self.send("voice.transfer", language)
        return self.take_spoken()

    def staff_key(self, digit: str) -> None:
        """Staff hold the call: a key press is shown in the staff transcript (the AI is silent)."""
        self.event("staff_key", key=digit if digit in "123456789" else "?")
        self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text) "
            "VALUES (%s, 'patient', %s)",
            (self.conv.id, f"[key {digit}]"),
        )

    def unclear(self, text: str, language: str, reasons: list[str],
                advised: frozenset[str] | None = None) -> VoiceTurn:  # fmt: skip
        """An "[unclear audio]" final (item 4): recorded for staff (greyed out, flagged
        `asr_suspect`), never acted on and never in the turn history; the rules still run on it
        (they may only raise)."""
        self.event("asr_suspect", reasons=list(reasons)[:8])
        self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, asr_suspect) "
            "VALUES (%s, 'patient', %s, true)",
            (self.conv.id, text),
        )
        return self.partial(text, language, advised)

    # -- continuous red-flag monitoring (owner item 8, ADR 0030 §6) ----------------------------
    def monitor(self, text: str, language: str,
                advised: frozenset[str] = frozenset()) -> VoiceTurn:  # fmt: skip
        """Classifier + guard B on a caller turn that took a no-model path (key 0 / "staff",
        talking to staff). Monitoring only: the latch can only rise (rules ∪ classifier;
        uncertainty escalates, rule 2); a guard B flag alerts staff (with health content: nurse
        review) but sends no refusal (staff hold the call); escalation templates the safety
        layer sends are spoken."""
        before = self._latch()
        ctx = self._ctx(language)
        ctx.advised |= set(advised)
        esc = self._escalation()
        pt = PatientText(text)
        m = self.models
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(m.inbound.check, text) if m is not None and m.inbound else None
            e_out = esc.process_turn_union(pt, ctx, (m.classifier if m else None)
                                           or _DownClassifier())  # fmt: skip
            v = f.result() if f else _down_verdict()
        if v.label != "safe":
            health = tuple(e_out.health_reasons)
            if health:
                try:
                    esc.inbound_health_review(ctx, v, health)
                except Exception:  # noqa: BLE001 - fail toward humans
                    self.alert("inbound_blocked_health", "review", (f"inbound.{v.label}",))
            else:
                self.alert("inbound_blocked", "info", (f"inbound.{v.label}", f"inbound.{v.reason}"))
        self.out.audit.write(AuditEntry(
            actor_type="service", actor_id="voice.monitor", action="voice.monitor",
            entity_type="chat_conversation", entity_id=str(self.conv.id),
            patient_id=self.conv.patient_id,
            details={"guard_b": v.label, "route": ctx.latch.route.name.lower()}))  # fmt: skip
        after = self._latch()
        return VoiceTurn(self.take_spoken(), after.name.lower(), "monitor",
                         after >= Route.EMERGENCY, after >= Route.EMERGENCY > before,
                         advised=frozenset(ctx.advised))  # fmt: skip

    def repeat(self, language: str) -> list[Utterance]:
        """ASR flagged the final as suspect: the rules already ran on it; ask again. U-5: the
        full line (it names key 0) once; again right after it, the short line."""
        self.event("asr_suspect")
        if not (self._last_key() in ("voice.repeat", "voice.repeat_short")
                and self.send("voice.repeat_short", language).allowed):  # fmt: skip
            self.send("voice.repeat", language)
        return self.take_spoken()

    def still_there(self, language: str) -> list[Utterance]:
        """U-2: the caller has been silent: "Are you still there?" (never the whole menu). The
        question on the line stays open (TRANSPARENT). Until approved: voice.repeat."""
        self.event("still_there")
        if not self.send("voice.still_there", language).allowed:
            self.send("voice.repeat", language)
        return self.take_spoken()

    def _last_key(self) -> str | None:
        r = self.conn.execute(
            "SELECT template_key FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'assistant' ORDER BY id DESC LIMIT 1",
            (self.conv.id,),
        ).fetchone()
        return r[0] if r else None

    def listen(self, text: str, advised: frozenset[str] | None = None) -> VoiceTurn:
        """Waiting for / talking to staff: the transcript is recorded (staff see it live) and
        the red-flag rules run; the AI says nothing else."""
        dn = drug_annotate(text, conn=self.conn, verified_patient_id=self.verified)
        mid = self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, drug_names, "
            "input_method) VALUES (%s, 'patient', %s, %s, %s) RETURNING id",
            (self.conv.id, text, Jsonb(dn), self.input_method),
        ).fetchone()[0]
        self._audit_drug_names(mid, dn)
        return self.partial(text, self.conv.language, advised)

    # -- staff takeover (item 8): what staff did since `after_id` -------------------------------
    def staff_poll(self, after_id: int) -> tuple[str, list[tuple[int, str, str | None]]]:
        """(mode, [(message id, role, template key)]) of staff messages and the voice staff
        notices recorded by the backend since after_id. Staff text was checked (deterministic
        + guard B) before it was stored; notices went through the gate on the voice channel."""
        mode = self.conn.execute(
            "SELECT mode FROM clinic.chat_conversation_mode WHERE id = %s", (self.conv.id,)
        ).fetchone()[0]
        self.conv.mode = mode
        rows = self.conn.execute(
            "SELECT id, role, template_key FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND id > %s AND (role = 'staff' OR template_key IN ('voice.staff_joined', "
            "'voice.ai_resumed')) ORDER BY id",
            (self.conv.id, after_id),
        ).fetchall()
        return mode, [(r[0], r[1], r[2]) for r in rows]

    def staff_utterance(self, message_id: int) -> Utterance | None:
        r = self.conn.execute(
            "SELECT role, body_text, template_key FROM clinic.chat_messages WHERE id = %s "
            "AND conversation_id = %s",
            (message_id, self.conv.id),
        ).fetchone()
        if r is None:
            return None
        role, body, key = r
        if role == "staff" and key in QUICK_REPLY_KEYS:
            # A staff quick reply: an approved template, gate-passed on the voice channel by the
            # backend; spoken from the approved template audio (version + content hash).
            lang = "ur" if _DEVANAGARI.search(body) else "en"
            version = sha = None
            try:
                t, approval = self.out.gate.registry.current(key)
                if approval.content_sha256 == t.content_sha256 and lang in t.forms:
                    version, sha = t.version, t.content_sha256
            except Exception:  # noqa: BLE001 - no cache plan: the speaker speaks `body`
                log_event("voice.utterance_plan_failed", reason_code=key)
            self.event("staff_spoken", chat_message_id=message_id, template_key=key)
            return Utterance(f"quick-{message_id}", key, lang, body, version, sha)
        if role == "staff":
            if re.search(r"[\u0600-\u06FF]", body):
                # K-3 (ADR 0039 §9): accepted by the backend only after the staff checks and a
                # successful conversion; the same deterministic conversion gives the Urdu voice
                # its TTS form. If it cannot be converted now, it is not spoken (logged).
                from services.voice.urdu_tts import NotConvertible, to_tts  # noqa: PLC0415

                try:
                    tts, _k, _g = to_tts(body)
                except NotConvertible as exc:
                    log_event("voice.staff_urdu_not_spoken", reason_code=exc.code)
                    return None
                self.event("staff_spoken", chat_message_id=message_id)
                return Utterance(f"staff-{message_id}", "staff.message", "ur", tts)
            self.event("staff_spoken", chat_message_id=message_id)
            return Utterance(f"staff-{message_id}", "staff.message", "en", body)
        lang = "ur" if _DEVANAGARI.search(body) else "en"
        return Utterance(f"notice-{message_id}", key, lang, body)

    def last_message_id(self) -> int:
        return self._last_id()

    # -- identity by voice (item 6) -------------------------------------------------------------
    def _need_identity(self, kind: str, payload: dict, language: str, res: TurnResult) -> None:
        res.action = "identity_needed"
        self._pending_identity = (kind, payload)
        self._reply("voice.identity_ask_id", language, res)
        if res.action != "identity_needed":
            self._pending_identity = None

    def identity_prompt(self, step: str, language: str) -> list[Utterance]:
        key = {"id": "voice.identity_ask_id", "dob": "voice.identity_ask_dob",
               "code": "voice.identity_ask_code",
               "code_wrong": "voice.identity_code_wrong"}[step]  # fmt: skip
        self.event("identity_step", step=step)
        if not self.send(key, language).allowed:
            self.handoff(language, f"chat.blocked.{key}")
        return self.take_spoken()

    def identity_heard(self, step: str) -> None:
        """A placeholder transcript row: identifiers, dates of birth and codes are never stored
        as transcript (only that the caller answered this step)."""
        self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text) "
            "VALUES (%s, 'patient', %s)",
            (self.conv.id, f"[identity answer: {step}; not stored]"),
        )

    def _locked(self, language: str) -> list[Utterance]:
        self.event("identity_locked")
        spoken = self.take_spoken()
        if not any(u.template_key == "identity.locked" for u in spoken):
            self.send("identity.locked", language,
                      {"clinic_phone": config_slot(self.out.config, "clinic_phone")})  # fmt: skip
            spoken += self.take_spoken()
        return spoken

    def identity_check(self, digits: str, dob: dt.date, language: str
                       ) -> tuple[str, list[Utterance]]:  # fmt: skip
        """Identifier + date of birth -> the verifier (OTP by SMS to the registered phone if
        they match; the SAME spoken answer either way)."""
        mrn, phone = identifier(digits)
        with _VLOCK:
            step = _verifier(self.out).start(
                SessionContext(self.conv.ref), dob=dob, mrn=PatientText(mrn) if mrn else None,
                phone=PatientText(phone) if phone else None, channel="voice", language=language,
            )  # fmt: skip
        if step.status == "challenge_issued":
            return step.status, self.identity_prompt("code", language)
        if step.status == "locked":
            return step.status, self._locked(language)
        return step.status, self.identity_prompt("id", language)

    def identity_code(self, code: str, pending: tuple[str, dict] | None, language: str
                      ) -> tuple[str, list[Utterance]]:  # fmt: skip
        with _VLOCK:
            step = _verifier(self.out).confirm(SessionContext(self.conv.ref), PatientText(code),
                                               channel="voice", language=language)  # fmt: skip
        if step.status == "locked":
            return step.status, self._locked(language)
        if step.status != "verified" or step.verified_patient_id is None:
            return step.status, self.identity_prompt("code_wrong", language)
        pid = step.verified_patient_id
        if self.conv.patient_id is not None and self.conv.patient_id != pid:
            self.handoff(language, "voice.bound_to_another_patient")
            return "failed", self.take_spoken()
        if self.conv.patient_id is None:
            with self.conn.transaction():
                self.conn.execute(
                    "UPDATE clinic.chat_conversations SET patient_id = %s WHERE id = %s "
                    "AND patient_id IS NULL",
                    (pid, self.conv.id),
                )
                self.out.audit.write(AuditEntry("service", "voice.call", "chat.patient_bound",
                                                "chat_conversation", str(self.conv.id), pid,
                                                {"method": "voice_otp"}))  # fmt: skip
            self.conv.patient_id = pid
        self.verified = pid
        self.event("identity_verified")
        self.send("voice.identity_verified", language)
        res = TurnResult()
        if pending is not None:
            self._resume(pending, language, res)
        else:
            self._task_done(language, res)
        return "verified", self.take_spoken()

    def _resume(self, pending: tuple[str, dict], language: str, res: TurnResult) -> None:
        kind, payload = pending
        if kind == "book":
            self._confirm(payload, language, res)  # read back before booking (ADR 0032)
        elif kind == "slots":
            self._offer_slots(payload.get("query") or {}, 0, language, res)
        elif kind == "spec_menu":
            self._spec_menu(int(payload.get("page") or 0), language, res)
        elif kind == "cancel":
            self._cancel_confirm(payload["appointment_id"], language, res)
        else:
            self._appointments(self._appt_action, language, res)

    # -- verified self-service ------------------------------------------------------------------
    def _actor(self) -> Actor:
        return Actor("patient_session", f"voice:{self.conv.id}", self.verified)

    def _book(self, slot: dict, language: str, res: TurnResult,
              reschedule_of: str | None = None) -> None:  # fmt: skip
        pid = self.verified
        assert pid is not None  # noqa: S101 - callers check
        sched = Scheduler(self.conn, outbound=self.out)
        try:
            if reschedule_of:
                appt, _c = sched.reschedule(uuid.UUID(reschedule_of), uuid.UUID(slot["slot_id"]),
                                            actor=self._actor(), via="voice")  # fmt: skip
            else:
                appt, _c = sched.book(pid, uuid.UUID(slot["slot_id"]), via="voice",
                                      actor=self._actor())  # fmt: skip
        except (SchedulingError, ValueError, KeyError):
            res.action = "booking_failed"
            self.alert("voice_booking_help", "review", ("voice.slot_unavailable",))
            self._reply("chat.no_slots", language, res)
            return
        res.action = "rescheduled" if reschedule_of else "booked"
        self._memory = {}  # U-6: what the caller asked for is used up by the booking
        try:
            slots = appointment_slots(PgSystemData(self.conn), appt, pid)
            if not self.send("booking.appointment_confirmed", language, slots).allowed:
                self.handoff(language, "chat.confirmation_blocked")
            else:
                self.ask_deferred_intake(language)  # E-z: the intake deferred behind the offer
        except ProvenanceError:
            self.handoff(language, "chat.confirmation_unavailable")

    def _next_appointment(self) -> uuid.UUID | None:
        r = self.conn.execute(
            "SELECT a.id FROM clinic.appointments a JOIN clinic.slots s ON s.id = a.slot_id "
            "WHERE a.patient_id = %s AND a.status = 'booked' AND s.starts_at > now() "
            "ORDER BY s.starts_at LIMIT 1",
            (self.verified,),
        ).fetchone()
        return r[0] if r else None

    # -- U-1: choosing which appointment (shared flow in ChatEngine; the voice forms) --------
    def _appointments(self, action: str | None, language: str, res: TurnResult,
                      offset: int = 0) -> None:  # fmt: skip
        if not APPOINTMENT_SELF_SERVICE:
            appt = self._next_appointment()
            res.action = "appointment_handoff" if appt else "no_appointment"
            if appt is None:
                self._reply("voice.no_appointment", language, res)
                return
            self.alert("voice_callback_request", "review",
                       ("voice.appointment_change", f"appointment:{appt}"))  # fmt: skip
            self._reply("voice.appointment_handoff", language, res)
            return
        super()._appointments(action, language, res, offset)

    def _present_appointments(self, page: list[dict], payload: dict, language: str,
                              res: TurnResult) -> None:  # fmt: skip
        """Up to 3 appointments read out (date, time, doctor from the rows), then "which one?".
        Until voice.appt_choice_1 is approved: the earlier behaviour (the soonest one read out
        with "1 change, 2 cancel")."""
        for i, (key, a) in enumerate(zip(APPT_CHOICE_KEYS, page, strict=False)):
            minted = self._appt_slots(a["appointment_id"], res, language)
            if minted is None:
                return
            if not self.send(key, language, minted).allowed:
                if i == 0:
                    self._appointment_read(page[0]["appointment_id"], language, res)
                    return
                res.action = "handoff"
                self.handoff(language, f"chat.blocked.{key}")
                return
        if not self.send("voice.appt_choose", language).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.appt_choose")
            return
        self._offer("appt_list", payload)

    def _appointment_read(self, appointment_id: str, language: str, res: TurnResult, *,
                          only: bool = False) -> None:  # fmt: skip
        """Read back with "1 change, 2 cancel": voice.appointment_chosen after a choice from the
        list; voice.appointment_next (approved earlier) when it is the only one, or until the
        new template is approved."""
        key = "voice.appointment_next" if only else "voice.appointment_chosen"
        minted = self._appt_slots(appointment_id, res, language)
        if minted is None:
            return
        res.action = "appointment_read"
        if not self.send(key, language, minted).allowed and (
            key == "voice.appointment_next"
            or not self.send("voice.appointment_next", language, minted).allowed
        ):
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.appointment_next")
            return
        self._offer("appointment", {"appointment_id": appointment_id})

    def _read_back_slots(self, minted: dict) -> dict:
        return minted  # spoken: provider, date, time (H12-C3), verified callers only

    def _read_back_refused(self, appointment_id: str, language: str, res: TurnResult) -> None:
        """A new read-back not approved yet: the "1 change, 2 cancel" one (approved earlier)."""
        self._appointment_read(appointment_id, language, res, only=True)

    def _change_slots(self, appointment_id: str, language: str, res: TurnResult) -> None:
        # U-6: a day / specialty / doctor the caller already gave on this call is used
        self._offer_slots(dict(self._memory), 0, language, res, reschedule_of=appointment_id)

    def _need_verified(self, language: str, res: TurnResult) -> None:
        self._need_identity("appointments", {}, language, res)

    def _next_appointment(self) -> uuid.UUID | None:
        r = self.conn.execute(
            "SELECT a.id FROM clinic.appointments a JOIN clinic.slots s ON s.id = a.slot_id "
            "WHERE a.patient_id = %s AND a.status = 'booked' AND s.starts_at > now() "
            "ORDER BY s.starts_at LIMIT 1",
            (self.verified,),
        ).fetchone()
        return r[0] if r else None

    # -- U-2: the menu once per call ------------------------------------------------------------
    def _task_done(self, language: str, res: TurnResult) -> None:
        self._anything_else(language, res)

    def _anything_else(self, language: str, res: TurnResult) -> None:
        """'Anything else? Say it, or press * to hear the options again.' Until approved: the
        menu (the earlier behaviour)."""
        if not self.send("voice.anything_else", language).allowed:
            self._reply("chat.menu", language, res)

    def _not_understood(self, language: str, res: TurnResult) -> None:
        self._miss(getattr(self, "_turn_text", "") or "", language, res, "voice.not_understood")

    # -- ADR 0041 §4: not understood, once in general terms, then specific, then by keypad --------
    def misheard(self, text: str, language: str) -> list[Utterance]:
        """The orchestrator could not use the caller's words ("[unclear audio]"; the rules have
        already run on them). Nothing is acted on: at most a yes / no question is asked."""
        self._miss(text, language, TurnResult(), "voice.repeat")
        return self.take_spoken()

    def _miss(self, text: str, language: str, res: TurnResult, general: str) -> None:
        """1st time: what was probably said ("Did you say Friday?"), or one general "please say
        it again"; 2nd: a specific question for this step; 3rd: this step's keypad options. The
        general line is never said twice in a row. A question on the line stays open."""
        self._misses += 1
        self._missed = True
        offer = self._current_offer()
        kind = offer[0] if offer and offer[0] != "menu" else None
        res.action = "not_understood"
        if kind in COMMIT_OFFERS or kind in ("clarify_doctor", "clarify_heard", "intake_offer"):
            if not self.send("voice.reask_yes_no", language).allowed:
                self._reask(offer, False, language, res)
            return
        if kind in ("intake", "verify", "appointment"):
            self._reask(offer, False, language, res)
            return
        if self._ask_heard(text, offer if kind else None, language):
            res.action = "clarify_heard"
            return
        if kind is not None:  # numbered choices
            if self._misses < 3 and self.send("voice.reask_number", language).allowed:
                return
            self._options_again(offer, language, res)  # type: ignore[arg-type]
            res.action = "not_understood" if res.action != "handoff" else res.action
            return
        # until voice.not_understood is approved: the approved "did not catch that" (2026-12-24)
        if self._misses == 1 and (self.send(general, language).allowed
                                  or self.send("voice.repeat", language).allowed):  # fmt: skip
            return
        if self._misses == 2 and self.send("voice.reask_task", language).allowed:
            return
        if not self.send("voice.keypad_menu", language).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.keypad_menu")

    def _options_again(self, offer: tuple[str, dict], language: str, res: TurnResult) -> None:
        kind, p = offer
        if kind == "appt_list":
            self._appointments(p.get("action"), language, res, int(p.get("offset") or 0))
        elif kind == "slots" and p.get("query") is not None:
            self._present_slots(p["slots"], p, language, res, "reask")
        else:
            self._reask(offer, False, language, res)

    def _ask_heard(self, text: str, offer: tuple[str, dict] | None, language: str) -> bool:
        """ "Did you say Friday?" / "Did you say a skin doctor?": only when the words name exactly
        one day or kind of doctor. The question is a fixed approved text; the value is a date or
        a specialty code computed here, used only after a deterministic yes / key 1."""
        got = heard_value(text, self.today())
        if got is None or (offer is not None and offer[0] == "appt_list"):
            return False
        key, field, value = got
        if key in self._denied or not self.send(key, language).allowed:
            return False
        payload: dict[str, Any] = {"key": key, "field": field, "value": value}
        if offer is not None:
            payload["back"] = [offer[0], offer[1]]
        self._offer("clarify_heard", payload)
        return True

    def _heard_answer(self, yes: bool, p: dict, language: str, res: TurnResult) -> None:
        back = p.get("back")
        if yes:
            from services.chat.intent import IntentOutcome  # noqa: PLC0415

            q = dict((back[1].get("query") or {}) if back else {})
            q = {k: v for k, v in q.items() if k in ("date", "specialty", "week", "part")}
            if p["field"] == "date":
                q.pop("week", None)
            q[p["field"]] = p["value"]
            self._nlu_provider = (back[1].get("query") or {}).get("provider_id") if back else None
            if p["field"] == "specialty":
                self._nlu_provider = None
            self._turn_text = ""  # the words were unclear: only the confirmed value counts
            self._memory.update({k: v for k, v in q.items() if k == "part"})
            self._act(IntentOutcome("ok", "book_appointment", q, None, "heard-confirmed",
                                    "voice-heard-v1"), language, res)  # fmt: skip
            return
        self._denied.add(p["key"])
        if back:
            self._options_again((back[0], back[1]), language, res)
            return
        self._missed = True
        self._misses = max(self._misses, 2)
        res.action = "not_understood"
        if not self.send("voice.reask_task", language).allowed:
            self._reply("voice.keypad_menu", language, res)

    def expects_choice(self, text: str) -> bool:
        """Like `expects`, but not for a read-back that commits something: there a doubtful
        "yes" is asked again (wrong-action rate 0)."""
        offer = self._current_offer()
        return offer is not None and offer[0] not in COMMIT_OFFERS and self.expects(text)

    def _audit_intent(self, o: Any) -> None:
        self.last_understood = {
            "intent": o.intent or o.status,
            **{k: v for k, v in (o.slots or {}).items() if k in ("date", "time", "specialty")},
        }
        super()._audit_intent(o)

    def anything_else(self, language: str) -> list[Utterance]:
        """U-2: the orchestrator's "Anything else?" after a finished booking or cancellation."""
        self._anything_else(language, TurnResult())
        return self.take_spoken()

    def _menu_repeat(self, language: str, res: TurnResult) -> None:
        self.event("menu_repeat")
        res.action = "menu_repeat"
        self._reply("chat.menu", language, res)

    def menu_replay(self, language: str) -> list[Utterance]:
        """E-5: the * key. A fixed key with no words in it: nothing for the classifier or guard B
        to judge, so the menu does not depend on the AI. A SPOKEN "repeat" is speech and still
        takes the full safety path."""
        self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, input_method) "
            "VALUES (%s, 'patient', '*', 'key')", (self.conv.id,),
        )  # fmt: skip
        self._audit_constrained(("menu", "repeat"), "skipped_fixed_key")
        self._menu_repeat(language, TurnResult())
        return self.take_spoken()

    def _match(self, text: str, offer: tuple[str, dict] | None) -> tuple[str, Any] | None:
        if repeat_request(text):
            return ("menu", "repeat")  # U-2: only * / "repeat" plays the menu again
        c = self._match_offer(text, offer)
        if c is None and _key(text) is not None:
            # V-2: a key (or a spoken single digit) that fits no offered question is a menu
            # choice; it never reaches the intent model.
            return ("menu", MENU_KEYS.get(_key(text) or "", "other"))
        return c

    # R-1 / R-2 (owner call test 2026-12-23, ADR 0036): "Sorry, I did not catch that" re-asks
    # the SAME question, so it never replaces the pending offer; a key or a spoken answer after
    # it still answers the question on the line (before, it fell through to the menu keys).
    TRANSPARENT = ("voice.repeat", "voice.repeat_short", "voice.still_there",
                   "voice.reask_number", "voice.reask_yes_no",
                   # ADR 0040: a clarifying question / a polite refusal keeps the question open
                   "voice.clarify_option", "voice.out_of_scope", "voice.abuse_warning",
                   # ADR 0041: "I did not understand" keeps the question open too
                   "voice.not_understood")  # fmt: skip

    def _current_offer(self) -> tuple[str, dict] | None:
        r = self.conn.execute(
            "SELECT o.kind, o.payload FROM clinic.chat_offers o WHERE o.conversation_id = %s "
            "AND o.chat_message_id = (SELECT max(id) FROM clinic.chat_messages "
            "WHERE conversation_id = %s AND role = 'assistant' "
            "AND (template_key IS NULL OR template_key <> ALL(%s))) ORDER BY o.id DESC LIMIT 1",
            (self.conv.id, self.conv.id, list(self.TRANSPARENT)),
        ).fetchone()
        return (r[0], r[1]) if r else None

    def expects(self, text: str) -> bool:
        """True if `text` answers the question on the line (a pending offer). Used to keep an
        expected short answer ("one", "change", "ji haan") from being taken as noise (R-1)."""
        try:
            return self._match_offer(text, self._current_offer()) is not None
        except Exception:  # noqa: BLE001 - unknown = keep the noise protection
            return False

    def _match_offer(self, text: str, offer: tuple[str, dict] | None) -> tuple[str, Any] | None:
        t = (flow.normalise_reply(text) or "").strip()
        kind = offer[0] if offer else None
        yn = choices.yes_no(text)
        if kind == "confirm":
            if t in CONFIRM_YES or yn == "yes":
                return ("confirm_yes", offer[1])  # type: ignore[index]
            if t in CONFIRM_NO or yn == "no":
                return ("confirm_no", offer[1])  # type: ignore[index]
            return None
        if kind == "clarify_heard":  # ADR 0041
            if t in CONFIRM_YES or yn == "yes":
                return ("heard_yes", offer[1])  # type: ignore[index]
            if t in CONFIRM_NO or yn == "no":
                return ("heard_no", offer[1])  # type: ignore[index]
            return None
        if kind in ("cancel_confirm", "change_confirm"):
            pre = kind.split("_")[0]
            if t in CONFIRM_YES or yn == "yes":
                return (f"{pre}_yes", offer[1]["appointment_id"])  # type: ignore[index]
            if t in CONFIRM_NO or yn == "no":
                return (f"{pre}_no", offer[1]["appointment_id"])  # type: ignore[index]
            return None
        if kind == "appt_list":
            p = offer[1]  # type: ignore[index]
            ids = p.get("ids") or []
            if (t in NEXT_WORDS or t in NEXT_REPLIES) and p.get("more"):
                return ("appt_next", p)
            n = choices.option_number(text, len(ids))
            if n is not None:
                return ("appt_pick", {"appointment_id": ids[n - 1], "action": p.get("action")})
            return None
        if kind == "spec_menu":  # K-2
            p = offer[1]  # type: ignore[index]
            if t in NEXT_WORDS:
                return ("spec_more", {"page": int(p.get("page") or 0) + 1})
            n = choices.option_number(text, len(p.get("specs") or []))
            return ("spec_pick", {"specialty": p["specs"][n - 1]}) if n else None
        if kind == "day_choice":  # K-2
            p = offer[1]  # type: ignore[index]
            if t in NEXT_WORDS:
                return ("day_more", {**p, "offset": int(p.get("offset") or 0) + DAY_PAGE})
            days = p.get("days") or []
            n = choices.option_number(text, len(days))
            if n:
                return ("day_pick", {"query": {**(p.get("query") or {}), "date": days[n - 1]}})
            return None
        if kind == "slots" and t in NEXT_WORDS and offer[1].get("query") is not None:  # type: ignore[index]
            return ("slots_next", offer[1])  # type: ignore[index]
        if offer is not None and offer[0] == "drug_readback":
            n = flow.match_number(text, 2) or flow.match_choice(text, 2)
            return ("drug_readback", "yes" if n == 1 else "no") if n else None
        if offer is not None and offer[0] == "appointment":
            t = (flow.normalise_reply(text) or "").strip()
            act = choices.appointment_action(text)
            if t in CANCEL_WORDS or act == "cancel":
                return ("appt_cancel", offer[1]["appointment_id"])
            if t in CHANGE_WORDS or act == "change":
                return ("appt_change", offer[1]["appointment_id"])
            return None
        if kind == "slots":
            slots = offer[1].get("slots") or []  # type: ignore[index]
            n = choices.option_number(text, len(slots))
            if n is not None:  # the call grammar: "one", "the first one", "اوپشن ون" ...
                c = ("slot", slots[n - 1])
                extra = {k: offer[1][k] for k in ("reschedule_of", "query", "offset")  # type: ignore[index]
                         if offer[1].get(k) is not None}  # type: ignore[index]  # fmt: skip
                return ("slot", {**c[1], **extra}) if extra else c
        c = super()._match(text, offer)
        if c is not None and c[0] == "slot" and offer:
            extra = {k: offer[1][k] for k in ("reschedule_of", "query", "offset")
                     if offer[1].get(k) is not None}  # fmt: skip
            return ("slot", {**c[1], **extra}) if extra else c
        return c

    # -- voice versions of the screen actions ---------------------------------------------------
    def _offer_slot(self, slot: dict, language: str, res: TurnResult, action: str,
                    reschedule_of: str | None = None) -> bool:  # fmt: skip
        try:
            minted = slot_time_slots(PgSystemData(self.conn), uuid.UUID(slot["slot_id"]))
        except (ProvenanceError, ValueError, KeyError):
            return False
        res.action = action
        if not self.send("voice.slot_offered", language, minted).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.slot_offered")
            return True
        extra = {"reschedule_of": reschedule_of} if reschedule_of else {}
        self._offer("slots", {"slots": [slot], **extra})
        return True

    def _act(self, o, language: str, res: TurnResult) -> None:  # noqa: ANN001
        i = o.intent or "other"
        # U-6: a day / specialty / doctor said on this call is remembered for the booking or
        # change (system values only: the parsed date, the specialty code, the provider id).
        said = {k: o.slots[k] for k in ("date", "specialty", "week", "time")
                if (o.slots or {}).get(k)}  # fmt: skip
        if (o.slots or {}).get("date") and not (o.slots or {}).get("week"):
            self._memory.pop("week", None)
        if getattr(o, "part_of_day", None):
            said["part"] = o.part_of_day
        # ADR 0040: with the understanding call the doctor is the RESOLVED one (a doubtful name
        # was asked back first); otherwise (keypad / clarified answers) the phonetic match.
        from services.chat.nlu import NluOutcome  # noqa: PLC0415

        nlu_prov = getattr(self, "_nlu_provider", None)
        if nlu_prov is not None or isinstance(o, NluOutcome):
            prov = uuid.UUID(nlu_prov) if nlu_prov else None
        else:
            prov = self._provider_in(getattr(self, "_turn_text", "") or "")
        if prov is not None:
            said["provider_id"] = str(prov)
            self._memory.pop("doctor_doubt", None)
        # a new kind of doctor replaces the doctor named earlier, and the other way round
        if "provider_id" in said:
            self._memory.pop("specialty", None)
        elif "specialty" in said:
            self._memory.pop("provider_id", None)
        self._memory.update(said)
        if i == "book_appointment":
            # ADR 0032: day / specialty from the intent (deterministic date parser first),
            # doctor from the clinic's provider list; identity first, then up to 3 free times.
            q = dict(self._memory)
            res.action = i
            if self.verified is None:
                self._need_identity("slots", {"query": q}, language, res)
            else:
                self._offer_slots(q, 0, language, res)
            return
        if i in ("reschedule_appointment", "cancel_appointment", "verify_identity"):
            self._appt_action = APPT_INTENT_ACTION.get(i)
            if self.verified is None:
                self._need_identity("appointments", {}, language, res)
            elif i == "verify_identity":
                self._task_done(language, res)
            else:
                self._appointments(self._appt_action, language, res)
            return
        if i == "medication_refill_request" and self._drug_readback(language, res):
            return
        super()._act(o, language, res)

    # -- drug-name read-back (ADR 0029 §7; owner conditions 2026-12-08) -------------------------
    def _drug_readback(self, language: str, res: TurnResult) -> bool:
        """Refill request naming ONE recognised medicine: staff are alerted first (as for every
        clinical question, so "no" or no answer still leaves it with staff as UNCONFIRMED), then
        the name is read back through voice.drug_readback. The slot is minted from the formulary
        (formulary_drug_slot), never from the heard text. False -> the normal clinical hand-off."""
        cand = readback_candidate(self._last_patient_drug_names())
        if cand is None:
            return False
        try:
            slot = {"drug_name": formulary_drug_slot(*cand)}
        except ProvenanceError:
            return False
        codes = ("intent.medication_refill_request", "drug.unconfirmed")
        self.alert("chat_clinical_question", "review", codes)
        self.alert("chat_clinical_question", "review", codes, audience="nurse")
        if not self.send("voice.drug_readback", language, slot).allowed:
            res.action = "medication_refill_request"
            self._reply("chat.clinical_question_handoff", language, res)  # may set "handoff"
            return True
        res.action = "drug_readback"
        self._offer("drug_readback", {"formulary_id": cand[0], "name": cand[1]})
        return True

    def _last_patient_drug_names(self) -> dict | None:
        r = self.conn.execute(
            "SELECT drug_names FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'patient' AND NOT asr_suspect ORDER BY id DESC LIMIT 1",
            (self.conv.id,),
        ).fetchone()
        return r[0] if r else None

    def _urgent_offer(self, language: str, res: TurnResult) -> bool:
        """Returns True if something is left open (a same-day time, or the identity questions).
        T-15 (owner 2026-12-23): a caller who has not verified hears "to book a same-day
        appointment I first need to confirm your identity", then the identity questions; once
        verified, the same-day times are offered (`_resume` "slots" with today's date). Until
        that template is approved: the earlier behaviour (one time offered; identity when the
        caller chooses it)."""
        today = self.today()
        slots = free_slots(self.conn, {"date": today.isoformat()}, today, limit=1)
        if slots and self.verified is None and self.send(URGENT_VERIFY, language).allowed:
            self._need_identity("slots", {"query": {"date": today.isoformat()}}, language, res)
            return res.action == "identity_needed"
        if slots and self._offer_slot(slots[0], language, res, "escalated_urgent"):
            return res.action == "escalated_urgent"
        res.action = "escalated_urgent"
        self.alert("urgent_callback_today", "urgent", ("chat.urgent_no_same_day_slot",))
        self._reply("chat.urgent_call_today", language, res)
        return False

    def _do_constrained(self, c: tuple[str, Any], language: str, res: TurnResult) -> None:
        if c[0] == "drug_readback":
            # yes -> staff see the formulary name as caller-CONFIRMED (still staff review, never
            # an action); no -> unrecognised. Never a retry with the next suggestion.
            code = "drug.caller_confirmed" if c[1] == "yes" else "drug.unrecognised"
            self.alert("chat_clinical_question", "review", (code,))
            res.action = "drug_readback_" + c[1]
            self._reply("chat.clinical_question_handoff", language, res)
            return
        kind, value = c
        if kind == "slot":
            slot = {k: v for k, v in value.items()
                    if k not in ("reschedule_of", "query", "offset")}  # fmt: skip
            payload = {"slot": slot, "reschedule_of": value.get("reschedule_of"),
                       "query": value.get("query"), "offset": value.get("offset", 0)}  # fmt: skip
            if self.verified is None:
                self._need_identity("book", payload, language, res)
            else:
                self._confirm(payload, language, res)  # never booked without the read-back
            return
        if kind == "confirm_yes":
            if self.verified is None:
                self._need_identity("book", value, language, res)
            else:
                self._book(value["slot"], language, res, value.get("reschedule_of"))
            return
        if kind in ("confirm_no", "slots_next"):
            step = SLOT_PAGE if kind == "slots_next" else 0
            self._offer_slots(value.get("query") or {}, int(value.get("offset") or 0) + step,
                              language, res, reschedule_of=value.get("reschedule_of"))  # fmt: skip
            return
        if kind in ("heard_yes", "heard_no"):
            self._heard_answer(kind == "heard_yes", value, language, res)
            return
        if kind == "spec_more":
            self._spec_menu(int(value["page"]), language, res)
            return
        if kind == "spec_pick":
            self._day_menu({"specialty": value["specialty"]}, 0, language, res)
            return
        if kind == "day_more":
            self._day_menu(value.get("query") or {}, int(value["offset"]), language, res)
            return
        if kind == "day_pick":
            self._offer_slots(value["query"], 0, language, res)
            return
        if kind == "menu" and value == "repeat":
            self._menu_repeat(language, res)
            return
        if kind == "menu":
            self._menu(value, language, res)
            return
        super()._do_constrained(c, language, res)

    def _reask(self, offer, repeat: bool, language: str, res: TurnResult) -> None:  # noqa: ANN001
        if (not repeat and offer and offer[0] == "clarify_heard"
                and self.send(offer[1]["key"], language).allowed):  # fmt: skip
            self._offer(*offer)
            res.action = "reask"
            return
        if not repeat and offer and offer[0] == "spec_menu":  # K-2: the same menu page again
            self._spec_menu(int(offer[1].get("page") or 0), language, res)
            res.action = "reask"
            return
        if not repeat and offer and offer[0] == "day_choice":
            self._day_menu(offer[1].get("query") or {}, int(offer[1].get("offset") or 0),
                           language, res)  # fmt: skip
            res.action = "reask"
            return
        if not repeat and offer and offer[0] == "slots" and offer[1].get("query") is not None:
            res.action = "reask"
            self._present_slots(offer[1]["slots"], offer[1], language, res, "reask")
            return
        if not repeat and offer and offer[0] == "confirm":
            self._confirm(offer[1], language, res)
            res.action = "reask" if res.action == "confirm_asked" else res.action
            return
        if not repeat and offer and offer[0] in ("cancel_confirm", "change_confirm", "confirm",
                                                  "appt_list", "slots"):  # fmt: skip
            # U-5: a short re-ask; the question on the line stays open (TRANSPARENT)
            key = "voice.reask_number" if offer[0] in ("appt_list", "slots") else \
                "voice.reask_yes_no"  # fmt: skip
            if self.send(key, language).allowed:
                res.action = "reask"
                return
        if not repeat and offer and offer[0] == "cancel_confirm":
            self._cancel_confirm(offer[1]["appointment_id"], language, res)
            res.action = "reask" if res.action == "cancel_confirm" else res.action
            return
        if not repeat and offer and offer[0] == "change_confirm":
            self._change_confirm(offer[1]["appointment_id"], language, res)
            res.action = "reask" if res.action == "change_confirm" else res.action
            return
        if not repeat and offer and offer[0] == "appt_list":
            self._appointments(offer[1].get("action"), language, res,
                               int(offer[1].get("offset") or 0))  # fmt: skip
            res.action = "reask" if res.action == "appointments" else res.action
            return
        if not repeat and offer and offer[0] == "appointment":
            self._appointment_read(offer[1]["appointment_id"], language, res)
            res.action = "reask" if res.action == "appointment_read" else res.action
            return
        if not repeat and offer and offer[0] == "slots" and offer[1].get("slots"):
            res.action = "reask"
            if self._offer_slot(offer[1]["slots"][0], language, res, "reask"):
                return
        super()._reask(offer, repeat, language, res)

    # -- call / chat parity (owner 2026-12-22, ADR 0032) ----------------------------------------
    def _provider_in(self, text: str) -> uuid.UUID | None:
        """The ONE active provider whose name (full, or surname alone) the caller said, in Latin
        or Urdu script, exactly or phonetically (K-1, ADR 0039 §7); None if none or ambiguous.
        Names come from the clinic's provider list, never from the text."""
        from services.voice.provider_match import Provider, match_provider  # noqa: PLC0415

        rows = self.conn.execute(
            "SELECT id, display_name, display_name_ur FROM clinic.providers WHERE active"
        ).fetchall()
        return match_provider(text, [Provider(r[0], r[1], r[2]) for r in rows])

    def provider_terms(self) -> list[tuple[str, str | None, str | None]]:
        """(name, Urdu name, specialty) of the active providers, for ASR priming (system data)."""
        return self.conn.execute(
            "SELECT display_name, display_name_ur, specialty FROM clinic.providers WHERE active "
            "ORDER BY display_name"
        ).fetchall()

    def _find_slots(self, q: dict, offset: int, nearest: bool) -> list[dict[str, Any]]:
        """Open future slots for the query, nearest to the day asked for first (system data).
        `nearest` (nothing on that day): the closest time of each of the nearest DAYS first."""
        # a doctor named by the caller decides alone (their specialty is on their own row)
        spec = q.get("specialty") if not q.get("provider_id") else None
        spec = SPECIALTY_DB.get(spec, spec) if spec else None
        today = self.today()
        if q.get("date"):
            day = dt.date.fromisoformat(q["date"])
            center, end = local_day_bounds(day)
            if q.get("week"):  # ADR 0040: "next week": the 7 days from that Monday
                _, end = local_day_bounds(day + dt.timedelta(days=6))
            if q.get("time"):  # ADR 0040: "around 10:30": nearest to that time that day
                hh, mm = (int(x) for x in q["time"].split(":"))
                center = center + dt.timedelta(hours=hh, minutes=mm)
            if nearest:
                start, _ = local_day_bounds(max(today, day - dt.timedelta(days=NEAREST_DAYS)))
                _, end = local_day_bounds(day + dt.timedelta(days=DAY_HORIZON))
            else:
                start = center
        else:
            start, _ = local_day_bounds(today)
            _, end = local_day_bounds(today + dt.timedelta(days=DAY_HORIZON))
            center = start
        rows = self.conn.execute(
            "SELECT id, display_name, starts_at, ends_at FROM ("
            "SELECT s.id, p.display_name, s.starts_at, s.ends_at, "
            "abs(extract(epoch FROM s.starts_at - %(c)s)) AS dist, row_number() OVER ("
            "PARTITION BY (s.starts_at AT TIME ZONE 'Asia/Karachi')::date "
            "ORDER BY abs(extract(epoch FROM s.starts_at - %(c)s)), s.starts_at) AS n_that_day "
            "FROM clinic.slots s "
            "JOIN clinic.providers p ON p.id = s.provider_id WHERE s.status = 'open' "
            "AND p.active AND s.starts_at > now() AND s.starts_at >= %(a)s AND s.starts_at < %(b)s "
            "AND (%(sp)s::text IS NULL OR p.specialty = %(sp)s) "
            "AND (%(pv)s::uuid IS NULL OR p.id = %(pv)s::uuid) "
            "AND (%(lo)s::int IS NULL OR extract(hour FROM s.starts_at AT TIME ZONE "
            "'Asia/Karachi') >= %(lo)s) AND (%(hi)s::int IS NULL OR extract(hour FROM "
            "s.starts_at AT TIME ZONE 'Asia/Karachi') < %(hi)s)) x "
            "ORDER BY (%(near)s AND n_that_day > 1), dist, starts_at, id "
            "OFFSET %(o)s LIMIT %(n)s",
            {"a": start, "b": end, "c": center, "sp": spec, "pv": q.get("provider_id"),
             "o": offset, "n": SLOT_PAGE, "near": nearest,
             "lo": PARTS.get(q.get("part") or "", (None, None))[0],
             "hi": PARTS.get(q.get("part") or "", (None, None))[1]},
        ).fetchall()  # fmt: skip
        return [{"slot_id": str(r[0]), "provider_name": r[1], "starts_at": r[2].isoformat(),
                 "ends_at": r[3].isoformat()} for r in rows]  # fmt: skip

    def _offer_slots(self, q: dict, offset: int, language: str, res: TurnResult,
                     reschedule_of: str | None = None) -> None:  # fmt: skip
        """Up to 3 free times for the query (day, specialty, doctor), read out with their doctor;
        nothing on the day asked for -> the nearest free times; nothing at all -> front desk
        (callback queue)."""
        q = dict(q)
        doubt = q.pop("doctor_doubt", None)
        self._memory.pop("doctor_doubt", None)
        if doubt and self._ask_doctor(doubt, q, reschedule_of, language, res):
            return  # ADR 0040: "Did you mean Dr X?" (after identity)
        nearest = bool(q.pop("nearest", False)) and offset > 0  # "next" stays on the nearest days
        slots = self._find_slots(q, offset, nearest=nearest)
        if not slots and offset > 0:  # after the last time: the first ones again
            offset, nearest = 0, False
            slots = self._find_slots(q, 0, nearest=False)
        if not slots and q.get("part"):  # nothing in that part of the day: any time of day
            q.pop("part")
            slots = self._find_slots(q, 0, nearest=False)
        if not slots and q.get("date"):
            slots = self._find_slots(q, 0, nearest=True)
            if slots:
                nearest = True
                if not self.send("voice.no_slots_that_day", language).allowed:
                    res.action = "handoff"
                    self.handoff(language, "chat.blocked.voice.no_slots_that_day")
                    return
        if not slots:
            res.action = "no_slots"
            self.alert("voice_booking_help", "review", ("voice.no_slots",))
            self._reply("chat.no_slots", language, res)
            # what found nothing must not filter the caller's next request (owner call 28 Dec)
            self._memory.clear()
            return
        payload = {"query": {**q, **({"nearest": True} if nearest else {})}, "offset": offset}
        if reschedule_of:
            payload["reschedule_of"] = reschedule_of
        self._present_slots(slots, payload, language, res, "slots_offered")

    def _present_slots(self, slots: list[dict], payload: dict, language: str, res: TurnResult,
                       action: str) -> None:  # fmt: skip
        res.action = action
        for key, slot in zip(SLOT_CHOICE_KEYS, slots, strict=False):
            try:
                minted = slot_offer_slots(PgSystemData(self.conn), uuid.UUID(slot["slot_id"]))
            except (ProvenanceError, ValueError, KeyError):
                res.action = "handoff"
                self.handoff(language, "voice.slot_unavailable")
                return
            if not self.send(key, language, minted).allowed:
                res.action = "handoff"
                self.handoff(language, f"chat.blocked.{key}")
                return
        if not self.send("voice.slots_choose", language).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.slots_choose")
            return
        self._offer("slots", {**payload, "slots": slots[:SLOT_PAGE]})

    def _confirm(self, payload: dict, language: str, res: TurnResult) -> None:
        """The chosen time read back (doctor, day, time from the slot row) before booking."""
        try:
            sid = uuid.UUID(payload["slot"]["slot_id"])
            minted = slot_offer_slots(PgSystemData(self.conn), sid)
        except (ProvenanceError, ValueError, KeyError):
            res.action = "booking_failed"
            self.alert("voice_booking_help", "review", ("voice.slot_unavailable",))
            self._reply("chat.no_slots", language, res)
            return
        res.action = "confirm_asked"
        if not self.send("voice.booking_confirm", language, minted).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.booking_confirm")
            return
        self._offer("confirm", payload)

    def _cancel_confirm(self, appointment_id: str, language: str, res: TurnResult) -> None:
        try:
            minted = appointment_slots(PgSystemData(self.conn), uuid.UUID(appointment_id),
                                       self.verified)  # type: ignore[arg-type]  # fmt: skip
        except (ProvenanceError, ValueError):
            res.action = "handoff"
            self.handoff(language, "voice.appointment_unavailable")
            return
        res.action = "cancel_confirm"
        if not self.send("voice.cancel_confirm", language, minted).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.cancel_confirm")
            return
        self._offer("cancel_confirm", {"appointment_id": appointment_id})

    # -- ADR 0040: understanding, the voice forms -------------------------------------------------
    def _clarify_doctor(self, provider_id: str, o: Any, language: str, res: TurnResult) -> None:
        """A doubtful doctor name on a call (owner decision 2026-12-24, option (a)):
        voice.clarify_doctor is a PHI template for VERIFIED callers only, so the doubt is kept
        and "Did you mean Dr X?" is asked where the free times would be offered, after
        identity (`_offer_slots`)."""
        self._nlu_provider = None
        self._memory.pop("provider_id", None)
        self._memory["doctor_doubt"] = provider_id
        self._act(o, language, res)

    def _ask_doctor(self, provider_id: str, q: dict, reschedule_of: str | None, language: str,
                    res: TurnResult) -> bool:  # fmt: skip
        """True if "Did you mean Dr X?" was asked (verified caller, active doctor, template
        approved); False -> the times are offered without a doctor (never a guess)."""
        if self.verified is None or not self._send_clarify_doctor(provider_id, "", language, res):
            return False
        res.action = "clarify_doctor"
        self._offer("clarify_doctor", {"provider_id": provider_id, "query": q,
                                       "reschedule_of": reschedule_of})  # fmt: skip
        return True

    def _clarify_doctor_answer(self, answer: str, payload: dict, language: str,
                               res: TurnResult) -> None:  # fmt: skip
        q = dict(payload.get("query") or {})
        if answer == "yes":
            q["provider_id"] = self._memory["provider_id"] = payload["provider_id"]
        self._offer_slots(q, 0, language, res, reschedule_of=payload.get("reschedule_of"))

    def _send_clarify_doctor(self, provider_id: str, name: str, language: str, res: TurnResult
                             ) -> bool:  # fmt: skip
        """'Did you mean Dr X?': the name minted from the provider list (never the heard words)."""
        try:
            minted = provider_slots(PgSystemData(self.conn), uuid.UUID(provider_id))
        except (ProvenanceError, ValueError):
            return False
        return self.send("voice.clarify_doctor", language, minted).allowed

    def _send_clarify_option(self, offer: tuple[str, dict], language: str, res: TurnResult
                             ) -> None:  # fmt: skip
        """'Which one did you mean?' (transparent: the choices stay on the line); until
        approved: the short re-ask, then the earlier re-ask."""
        if self.send("voice.clarify_option", language).allowed:
            return
        if not self.send("voice.reask_number", language).allowed:
            self._reask(offer, False, language, res)

    def _nlu_reask_yes_no(self, offer: tuple[str, dict], language: str, res: TurnResult) -> None:
        """A yes / no only the model heard: the short yes / no question (transparent)."""
        if offer[0] == "clarify_doctor" or not self.send("voice.reask_yes_no", language).allowed:
            if offer[0] == "clarify_doctor":
                pid = offer[1].get("provider_id")
                name = next((d.name for d in self._doctors() if d.id == pid), None)
                if name and self._send_clarify_doctor(pid, name, language, res):
                    self._offer("clarify_doctor", offer[1])
                    return
            self._reask(offer, False, language, res)

    def _repeat_menu(self, language: str, res: TurnResult) -> None:
        self._menu_repeat(language, res)

    # -- K-2: keypad booking by kind of doctor and day (ADR 0039 §8) ------------------------------
    def _templates_ready(self, keys) -> bool:  # noqa: ANN001
        """True only when every one of these templates is approved and effective."""
        from services.safety.pg import PgTemplateStore  # noqa: PLC0415
        from services.safety.templates.registry import TemplateError  # noqa: PLC0415

        store = PgTemplateStore(self.conn)
        try:
            for key in keys:
                store.current(key)
        except (TemplateError, LookupError, KeyError):
            return False
        return True

    def _keypad_choices_ready(self) -> bool:
        """The kind-of-doctor menus are approved (else key 1 keeps the earlier flow)."""
        return self._templates_ready(k for k, _ in SPEC_MENU_PAGES if k not in SPEC_MENU_LATER)

    def _spec_pages(self) -> list[tuple[str, tuple[str, ...]]]:
        return [p for p in SPEC_MENU_PAGES
                if p[0] not in SPEC_MENU_LATER or self._templates_ready((p[0],))]  # fmt: skip

    def _day_choices_ready(self) -> bool:
        """The day menu is approved (else: the nearest free times, the earlier approved flow)."""
        return self._templates_ready((*DAY_CHOICE_KEYS, "voice.days_choose"))

    def _spec_menu(self, page: int, language: str, res: TurnResult) -> None:
        pages = self._spec_pages()
        page %= len(pages)
        key, specs = pages[page]
        res.action = "spec_menu"
        if not self.send(key, language).allowed:
            res.action = "handoff"
            self.handoff(language, f"chat.blocked.{key}")
            return
        self._offer("spec_menu", {"page": page, "specs": list(specs)})

    def _free_days(self, specialty: str | None) -> list[tuple[str, str]]:
        """(clinic-local date, the first free slot id that day) for days with free times, from
        today, for this kind of doctor; system data only."""
        start, _ = local_day_bounds(self.today())
        _, end = local_day_bounds(self.today() + dt.timedelta(days=DAY_HORIZON))
        rows = self.conn.execute(
            "SELECT DISTINCT ON (d) d, id FROM (SELECT (s.starts_at AT TIME ZONE 'Asia/Karachi')"
            "::date AS d, s.id, s.starts_at FROM clinic.slots s JOIN clinic.providers p "
            "ON p.id = s.provider_id WHERE s.status = 'open' AND p.active AND s.starts_at > now() "
            "AND s.starts_at >= %s AND s.starts_at < %s "
            "AND (%s::text IS NULL OR p.specialty = %s)) x ORDER BY d, starts_at",
            (start, end, specialty, specialty),
        ).fetchall()
        return [(r[0].isoformat(), str(r[1])) for r in rows]

    def _day_menu(self, q: dict, offset: int, language: str, res: TurnResult) -> None:
        """Up to 3 days with free times for this kind of doctor; 9 = later days (back to the
        first after the last). No free day at all -> the "no free times" path (front desk).
        Until every day-menu template is approved: the nearest free times (never silence)."""
        if not self._day_choices_ready():
            self._offer_slots(q, 0, language, res)
            return
        days = self._free_days(q.get("specialty"))
        if not days:
            self._offer_slots(q, 0, language, res)  # -> no_slots: callback queue, front desk
            return
        if offset >= len(days):
            offset = 0
        page = days[offset : offset + DAY_PAGE]
        res.action = "day_menu"
        for key, (_day, slot_id) in zip(DAY_CHOICE_KEYS, page, strict=False):
            try:
                minted = slot_time_slots(PgSystemData(self.conn), uuid.UUID(slot_id))
            except (ProvenanceError, ValueError):
                res.action = "handoff"
                self.handoff(language, "voice.slot_unavailable")
                return
            if not self.send(key, language, {"appt_date": minted["appt_date"]}).allowed:
                res.action = "handoff"
                self.handoff(language, f"chat.blocked.{key}")
                return
        if not self.send("voice.days_choose", language).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.days_choose")
            return
        self._offer("day_choice", {"query": q, "offset": offset, "days": [d for d, _ in page]})

    def _menu(self, choice: str, language: str, res: TurnResult) -> None:
        """A keypad-menu key (V-2): deterministic, never the intent model."""
        if choice == "book":
            res.action = "book_appointment"
            if self._keypad_choices_ready():  # K-2: kind of doctor, then day, then time
                if self.verified is None:
                    self._need_identity("spec_menu", {"page": 0}, language, res)
                else:
                    self._spec_menu(0, language, res)
            elif self.verified is None:
                self._need_identity("slots", {"query": {}}, language, res)
            else:
                self._offer_slots({}, 0, language, res)
        elif choice == "appointments":
            res.action = "appointments"
            self._appt_action = None  # key 2: hear the appointment, then change or cancel
            if self.verified is None:
                self._need_identity("appointments", {}, language, res)
            else:
                self._appointments(None, language, res)
        elif choice == "language":
            new = "en" if language == "ur" else "ur"
            self._switch(new, res)
        else:
            offer = self._current_offer()
            if offer is not None and offer[0] != "menu":
                self._reask(offer, False, language, res)  # the current question again
                return
            res.action = "reask"
            if not self.send("voice.keypad_menu", language).allowed:
                res.action = "handoff"
                self.handoff(language, "chat.blocked.voice.keypad_menu")

    # -- language switch ("Urdu mein baat karein" / key 8), any time after consent ---------------
    def set_language(self, language: str) -> None:
        self.conv.language = language

    def _switch(self, language: str, res: TurnResult) -> None:
        self.conv.language = language
        self.event("language_chosen", language=language, method="switch")
        res.action = f"language:{language}"
        if not self.send("voice.menu", language).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.menu")

    def switch_language(self, language: str) -> list[Utterance]:
        self._switch(language, TurnResult())
        return self.take_spoken()

    # -- keypad without the AI (AI unavailable, consent declined): bookings by keys -----------
    def key_noai(self, digit: str, language: str) -> VoiceTurn:
        """A key in keypad mode: the scheduling engine directly, NO model (ADR 0032; ADR 0030
        §6 exclusion): book (identity by keypad, free times by key, confirm, book, SMS), hear /
        change / cancel the next appointment, switch language. Callback only when nothing can
        be booked (front desk) or the caller presses 0."""
        self._pending_identity = None
        res = TurnResult()
        offer = self._current_offer()
        c = self._match(digit, offer)
        if c is None or c[0] in ("otp", "intake", "drug_readback", "intake_offer") or c == (
            "menu", "repeat"
        ):  # fmt: skip
            c = ("menu", "other")  # keypad mode: its own menu (no AI)
        try:
            self._do_constrained(c, language, res)
        except Exception:  # noqa: BLE001 - any fault: a person, never silence
            log_event("voice.key_error", reason_code="voice.key_error")
            res.action = "handoff"
            self.handoff(language, "voice.key_error")
        pending, self._pending_identity = self._pending_identity, None
        latch = self._latch()
        return VoiceTurn(self.take_spoken(), latch.name.lower(), res.action or "key",
                         latch >= Route.EMERGENCY, False,
                         pending if res.action == "identity_needed" else None)  # fmt: skip
