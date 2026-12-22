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
    ChatEngine,
    ChatOutbound,
    Conversation,
    TurnResult,
    _ChatTransport,
    _down_verdict,
    _DownClassifier,
    _Fixed,
    free_slots,
)
from services.frontdesk.scheduling import Actor, Scheduler, SchedulingError
from services.intake import flow
from services.safety.escalation import EscalationOutcome, EscalationService, TurnContext
from services.safety.gate import SessionContext
from services.safety.identity import IdentityVerifier
from services.safety.inbound import InboundSafetyService
from services.safety.pg import PgPatientDirectory, PgSystemData
from services.safety.ports import AuditEntry
from services.safety.provenance import (
    PatientText,
    ProvenanceError,
    appointment_slots,
    config_slot,
    formulary_drug_slot,
    slot_time_slots,
)
from services.safety.redflag.engine import Route
from services.speech.drugnames.transcript import annotate as drug_annotate
from services.speech.drugnames.transcript import readback_candidate
from services.speech.template_audio import split_form

VOICE_KEYS = {
    "chat.welcome": "voice.disclosure",
    "chat.menu": "voice.menu",
    "chat.no_slots": "voice.no_slots",
    "chat.verify_needed": "voice.verify_handoff",
    "chat.appointments_listed": "voice.verify_handoff",
    "chat.transfer_requested": "voice.transfer",
    "chat.staff_joined": "voice.staff_joined",
    "chat.ai_resumed": "voice.ai_resumed",
}
EVENT_KINDS = frozenset({
    "call_started", "disclosure_played", "consent_given", "consent_declined", "consent_timeout",
    "language_chosen", "staff_requested", "barge_in", "emergency_interrupt", "asr_suspect",
    "tts_fallback", "call_ended", "keypad_mode", "keypad_choice", "identity_step",
    "identity_verified", "identity_locked", "staff_spoken", "asr_down", "turn_hold",
    "turn_timeout", "reprompt", "staff_hold", "staff_key",
})  # fmt: skip
STAFF_HOLD_KEY = "voice.staff_hold"
# Owner item 8 (ADR 0030 §6): a constrained reply (spoken or keypad) is shown to the classifier
# and guard B as the text of the option chosen, never as the bare digit. Identifiers and codes are
# never sent to a model (None).
OPTION_TEXT: dict[str, str] = {
    "slot": "Yes, please book the appointment time you offered.",
    "drug_readback:yes": "Yes, that is the name of the medicine I said.",
    "drug_readback:no": "No, that is not the medicine I said.",
    "appt_cancel": "Please cancel my appointment.",
    "appt_change": "Please change my appointment to another time.",
    "intake:onset:today": "It started today.",
    "intake:onset:1_3_days": "It started 1 to 3 days ago.",
    "intake:onset:4_7_days": "It started 4 to 7 days ago.",
    "intake:onset:over_week": "It started more than a week ago.",
    "intake:severity:mild": "It is mild.",
    "intake:severity:moderate": "It is moderate.",
    "intake:severity:severe": "It is severe.",
    "intake:history:none": "No, none of these apply to me.",
    "intake:history:long_term_care": "I have a long-term condition and am under care for it.",
    "intake:history:pregnant": "I am pregnant.",
}


def option_text(c: tuple[str, Any]) -> str | None:
    """The fixed English text of the option a constrained reply chose (None = never sent)."""
    kind, value = c
    if kind in ("otp", "verify"):
        return None
    if kind == "intake":
        q, code = value
        return OPTION_TEXT.get(f"intake:{q}:{code}", f"My answer: {q} {code}.")
    if kind == "drug_readback":
        return OPTION_TEXT[f"drug_readback:{value}"]
    return OPTION_TEXT.get(kind)


# Synthetic MRN scheme (dev/test data: SYN-000101). A spoken / typed MRN is its digits; the
# clinic's prefix and width come from the deployment (CLINIC_MRN_PREFIX / _DIGITS).
MRN_PREFIX = os.environ.get("CLINIC_MRN_PREFIX", "SYN-")
MRN_DIGITS = int(os.environ.get("CLINIC_MRN_DIGITS", "6"))
CANCEL_WORDS = {"cancel", "cancel it", "cancel please", "2", "۲", "mansookh", "mansookh karein",
                "cancel karein", "cancel kar dein", "منسوخ", "منسوخ کریں", "کینسل",
                "کینسل کریں"}  # fmt: skip
CHANGE_WORDS = {"change", "change it", "reschedule", "1", "۱", "badal dein", "tabdeel",
                "change karein", "تبدیل", "تبدیل کریں", "بدل دیں"}  # fmt: skip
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


class VoiceBrain(ChatEngine):
    channel = "voice"

    _pending_identity: tuple[str, dict] | None = None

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
        """AI disclosure + transcript consent + language choice, in English then Urdu."""
        for lang in ("en", "ur"):
            if not self.send("voice.disclosure", lang).allowed:
                self.handoff(lang, "voice.disclosure_blocked")
                break
        self.event("disclosure_played")
        return self.take_spoken()

    def consent(self, given: bool, method: str, language: str, *,
                keypad: bool = False) -> list[Utterance]:  # fmt: skip
        self.event("consent_given" if given else "consent_declined", method=method,
                   language=language)  # fmt: skip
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
        """Always honoured, in every state. An open emergency keeps its severity on the alert."""
        latch = self._latch()
        self.event("staff_requested", method=method)
        sev = "emergency" if latch >= Route.EMERGENCY else "review"
        self.alert("voice_staff_requested", sev, ("voice.staff_requested",))
        self.send("voice.transfer", language)
        return self.take_spoken()

    # -- partial transcript: rules only, act at once --------------------------------------------
    def partial(self, text: str, language: str) -> VoiceTurn:
        ctx = self._ctx(language)
        before = ctx.latch.route
        out: EscalationOutcome = self._escalation().process_turn(PatientText(text), ctx,
                                                                 partial=True)  # fmt: skip
        after = ctx.latch.route
        raised = after >= Route.EMERGENCY > before
        if raised:
            self.event("emergency_interrupt", escalation_id=out.escalation_id,
                       alerts=list(out.alerts)[:8])  # fmt: skip
        return VoiceTurn(self.take_spoken(), after.name.lower(), "partial",
                         after >= Route.EMERGENCY, raised)  # fmt: skip

    # -- final transcript: the full chat pipeline -----------------------------------------------
    def final(self, text: str) -> VoiceTurn:
        before = self._latch()
        self._pending_identity = None
        res = self.turn(text)
        after = self._latch()
        pending, self._pending_identity = self._pending_identity, None
        return VoiceTurn(self.take_spoken(), res.route, res.action, after >= Route.EMERGENCY,
                         after >= Route.EMERGENCY > before,
                         pending if res.action == "identity_needed" else None)  # fmt: skip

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
        self.alert("voice_staff_unavailable", sev, (code,))

    def staff_hold(self, language: str) -> list[Utterance]:
        """Waiting for staff (or for a staff reply): a short approved hold message. Until
        `voice.staff_hold` is approved the gate refuses it and the approved transfer message is
        spoken instead (never silence, never an unapproved text)."""
        self.event("staff_hold")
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

    def unclear(self, text: str, language: str, reasons: list[str]) -> VoiceTurn:
        """An "[unclear audio]" final (item 4): recorded for staff (greyed out, flagged
        `asr_suspect`), never acted on and never in the turn history; the rules still run on it
        (they may only raise)."""
        self.event("asr_suspect", reasons=list(reasons)[:8])
        self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, asr_suspect) "
            "VALUES (%s, 'patient', %s, true)",
            (self.conv.id, text),
        )
        return self.partial(text, language)

    # -- continuous red-flag monitoring (owner item 8, ADR 0030 §6) ----------------------------
    def monitor(self, text: str, language: str) -> VoiceTurn:
        """Classifier + guard B on a caller turn that took a no-model path (key 0 / "staff",
        talking to staff). Monitoring only: the latch can only rise (rules ∪ classifier;
        uncertainty escalates, rule 2); a guard B flag alerts staff (with health content: nurse
        review) but sends no refusal (staff hold the call); escalation templates the safety
        layer sends are spoken."""
        before = self._latch()
        ctx = self._ctx(language)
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
                         after >= Route.EMERGENCY, after >= Route.EMERGENCY > before)  # fmt: skip

    def _constrained_safety(self, text: str, c: tuple[str, Any], offer: Any, pt: PatientText,  # noqa: ANN401
                            ctx: TurnContext, esc: EscalationService, language: str,
                            res: TurnResult) -> tuple[str, bool]:  # fmt: skip
        """Voice (owner decision, ADR 0030 §6, amends ADR 0024 §2 for calls): the rules run on
        what was pressed or said, then the classifier + guard B on the OPTION TEXT; the reply
        is still the approved template of that option unless they stop the turn."""
        esc.process_turn(pt, ctx)
        opt = option_text(c)
        m = self.models
        if opt is None:
            return "skipped_identifier", False
        if m is None:
            return "skipped_ai_unavailable", False
        opt_pt = PatientText(opt)
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(m.inbound.check, opt) if m.inbound else None
            e_out = esc.process_turn_union(opt_pt, ctx, m.classifier or _DownClassifier())
            v = f.result() if f else _down_verdict()
        inbound = InboundSafetyService(_Fixed(v), self.out.sender, self.out.alerts,
                                       self.out.audit, esc)  # fmt: skip
        in_out = inbound.handle(opt_pt, ctx, health_reasons=e_out.health_reasons,
                                reask_without_health=True)  # fmt: skip
        repeat = self._record_guard_flag(v, in_out, bool(e_out.health_reasons))
        if ctx.latch.route >= Route.EMERGENCY:
            return v.label, True
        if not in_out.proceed:
            res.action = in_out.action
            if in_out.action == "reask":
                self._reask(offer, repeat, language, res)
            return v.label, True
        return v.label, False

    def repeat(self, language: str) -> list[Utterance]:
        """ASR flagged the final as suspect: the rules already ran on it; ask again."""
        self.event("asr_suspect")
        self.send("voice.repeat", language)
        return self.take_spoken()

    def listen(self, text: str) -> VoiceTurn:
        """Waiting for / talking to staff: the transcript is recorded (staff see it live) and
        the red-flag rules run; the AI says nothing else."""
        dn = drug_annotate(text, conn=self.conn, verified_patient_id=self.verified)
        mid = self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, drug_names) "
            "VALUES (%s, 'patient', %s, %s) RETURNING id",
            (self.conv.id, text, Jsonb(dn)),
        ).fetchone()[0]
        self._audit_drug_names(mid, dn)
        return self.partial(text, self.conv.language)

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
        if role == "staff":
            if re.search(r"[\u0600-\u06FF]", body):
                return None  # refused by the backend for calls; never spoken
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
            self._reply("chat.menu", language, res)
        return "verified", self.take_spoken()

    def _resume(self, pending: tuple[str, dict], language: str, res: TurnResult) -> None:
        kind, payload = pending
        if kind == "book":
            self._book(payload["slot"], language, res, payload.get("reschedule_of"))
        else:
            self._read_appointment(language, res)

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
        try:
            slots = appointment_slots(PgSystemData(self.conn), appt, pid)
            if not self.send("booking.appointment_confirmed", language, slots).allowed:
                self.handoff(language, "chat.confirmation_blocked")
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

    def _read_appointment(self, language: str, res: TurnResult) -> None:
        appt = self._next_appointment()
        res.action = "appointment_read"
        if appt is None:
            self._reply("voice.no_appointment", language, res)
            return
        if not APPOINTMENT_SELF_SERVICE:
            res.action = "appointment_handoff"
            self.alert("voice_callback_request", "review",
                       ("voice.appointment_change", f"appointment:{appt}"))  # fmt: skip
            self._reply("voice.appointment_handoff", language, res)
            return
        try:
            slots = appointment_slots(PgSystemData(self.conn), appt, self.verified)
        except ProvenanceError:
            res.action = "handoff"
            self.handoff(language, "voice.appointment_unavailable")
            return
        if not self.send("voice.appointment_next", language, slots).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.appointment_next")
            return
        self._offer("appointment", {"appointment_id": str(appt)})

    def _cancel(self, appointment_id: str, language: str, res: TurnResult) -> None:
        try:
            Scheduler(self.conn, outbound=self.out).cancel(uuid.UUID(appointment_id),
                                                           actor=self._actor())  # fmt: skip
        except (SchedulingError, ValueError):
            res.action = "handoff"
            self.handoff(language, "voice.cancel_failed")
            return
        res.action = "cancelled"
        self._reply("voice.appointment_cancelled", language, res)

    def _match(self, text: str, offer: tuple[str, dict] | None) -> tuple[str, Any] | None:
        if offer is not None and offer[0] == "drug_readback":
            n = flow.match_number(text, 2) or flow.match_choice(text, 2)
            return ("drug_readback", "yes" if n == 1 else "no") if n else None
        if offer is not None and offer[0] == "appointment":
            t = (flow.normalise_reply(text) or "").strip()
            if t in CANCEL_WORDS:
                return ("appt_cancel", offer[1]["appointment_id"])
            if t in CHANGE_WORDS:
                return ("appt_change", offer[1]["appointment_id"])
            return None
        c = super()._match(text, offer)
        if c is not None and c[0] == "slot" and offer and offer[1].get("reschedule_of"):
            return ("slot", {**c[1], "reschedule_of": offer[1]["reschedule_of"]})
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
        if i == "book_appointment":
            slots = free_slots(self.conn, o.slots, self.today(), limit=1)
            if slots and self._offer_slot(slots[0], language, res, i):
                return
            res.action = i
            self.alert("voice_booking_help", "review", ("voice.no_slots",))
            self._reply("chat.no_slots", language, res)
            return
        if i in ("reschedule_appointment", "cancel_appointment", "verify_identity"):
            if self.verified is None:
                self._need_identity("appointments", {}, language, res)
            else:
                self._read_appointment(language, res)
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

    def _urgent_offer(self, language: str, res: TurnResult) -> None:
        today = self.today()
        slots = free_slots(self.conn, {"date": today.isoformat()}, today, limit=1)
        if slots and self._offer_slot(slots[0], language, res, "escalated_urgent"):
            return
        res.action = "escalated_urgent"
        self.alert("urgent_callback_today", "urgent", ("chat.urgent_no_same_day_slot",))
        self._reply("chat.urgent_call_today", language, res)

    def _do_constrained(self, c: tuple[str, Any], language: str, res: TurnResult) -> None:
        if c[0] == "drug_readback":
            # yes -> staff see the formulary name as caller-CONFIRMED (still staff review, never
            # an action); no -> unrecognised. Never a retry with the next suggestion.
            code = "drug.caller_confirmed" if c[1] == "yes" else "drug.unrecognised"
            self.alert("chat_clinical_question", "review", (code,))
            res.action = "drug_readback_" + c[1]
            self._reply("chat.clinical_question_handoff", language, res)
            return
        if c[0] == "slot":
            slot = {k: v for k, v in c[1].items() if k != "reschedule_of"}
            payload = {"slot": slot, "reschedule_of": c[1].get("reschedule_of")}
            if self.verified is None:
                self._need_identity("book", payload, language, res)
            else:
                self._book(slot, language, res, payload["reschedule_of"])
            return
        if c[0] in ("appt_cancel", "appt_change") and self.verified is None:
            self._need_identity("appointments", {}, language, res)  # never act unverified
            return
        if c[0] == "appt_cancel":
            self._cancel(c[1], language, res)
            return
        if c[0] == "appt_change":
            slots = free_slots(self.conn, {}, self.today(), limit=1)
            if not (slots and self._offer_slot(slots[0], language, res, "reschedule", c[1])):
                res.action = "reschedule"
                self.alert("voice_booking_help", "review", ("voice.no_slots",))
                self._reply("chat.no_slots", language, res)
            return
        super()._do_constrained(c, language, res)

    def _reask(self, offer, repeat: bool, language: str, res: TurnResult) -> None:  # noqa: ANN001
        if not repeat and offer and offer[0] == "slots" and offer[1].get("slots"):
            res.action = "reask"
            if self._offer_slot(offer[1]["slots"][0], language, res, "reask"):
                return
        super()._reask(offer, repeat, language, res)
