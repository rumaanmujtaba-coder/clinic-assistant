"""The voice call's brain: the SAME turn engine as the patient chat, on the `voice` channel
(Phase 7 part 2, ADR 0026).

`VoiceBrain` is `ChatEngine` with `channel = "voice"`: the same red-flag rules ∪ classifier v5,
guard B v3, intent, constrained replies, intake and decision A/B logic, the same latch rebuilt
from the escalation rows, the same ONE outbound gate. The differences are only in what is said:

- Screen templates map to spoken ones (`VOICE_KEYS`): "choose below" becomes one free time read
  out (`voice.slot_offered`, date and time minted from the slot row), identity work and booking
  confirmation go to staff (voice has no verification form yet), the menu is the spoken menu.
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

import re
import uuid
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
    free_slots,
)
from services.safety.escalation import EscalationOutcome
from services.safety.pg import PgSystemData
from services.safety.ports import AuditEntry
from services.safety.provenance import PatientText, ProvenanceError, slot_time_slots
from services.safety.redflag.engine import Route
from services.speech.template_audio import split_form

VOICE_KEYS = {
    "chat.welcome": "voice.disclosure",
    "chat.menu": "voice.menu",
    "chat.no_slots": "voice.no_slots",
    "chat.verify_needed": "voice.verify_handoff",
    "chat.appointments_listed": "voice.verify_handoff",
    "chat.transfer_requested": "voice.transfer",
}
EVENT_KINDS = frozenset({
    "call_started", "disclosure_played", "consent_given", "consent_declined", "consent_timeout",
    "language_chosen", "staff_requested", "barge_in", "emergency_interrupt", "asr_suspect",
    "tts_fallback", "call_ended",
})  # fmt: skip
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


class VoiceBrain(ChatEngine):
    channel = "voice"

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
                    "emergency_interrupt", "call_started", "call_ended"):  # fmt: skip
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

    def consent(self, given: bool, method: str, language: str) -> list[Utterance]:
        self.event("consent_given" if given else "consent_declined", method=method,
                   language=language)  # fmt: skip
        if given:
            self.event("language_chosen", language=language, method=method)
            self._reply("chat.menu", language, TurnResult())
        else:
            self.alert("voice_consent_declined", "review", ("voice.consent_declined",))
            self.send("voice.consent_declined", language)
        return self.take_spoken()

    def consent_timeout(self, language: str) -> list[Utterance]:
        self.event("consent_timeout")
        self.alert("voice_consent_declined", "review", ("voice.consent_timeout",))
        self.send("voice.consent_declined", language)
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
        res = self.turn(text)
        after = self._latch()
        return VoiceTurn(self.take_spoken(), res.route, res.action, after >= Route.EMERGENCY,
                         after >= Route.EMERGENCY > before)  # fmt: skip

    def repeat(self, language: str) -> list[Utterance]:
        """ASR flagged the final as suspect: the rules already ran on it; ask again."""
        self.event("asr_suspect")
        self.send("voice.repeat", language)
        return self.take_spoken()

    # -- voice versions of the screen actions ---------------------------------------------------
    def _offer_slot(self, slot: dict, language: str, res: TurnResult, action: str) -> bool:
        try:
            minted = slot_time_slots(PgSystemData(self.conn), uuid.UUID(slot["slot_id"]))
        except (ProvenanceError, ValueError, KeyError):
            return False
        res.action = action
        if not self.send("voice.slot_offered", language, minted).allowed:
            res.action = "handoff"
            self.handoff(language, "chat.blocked.voice.slot_offered")
            return True
        self._offer("slots", {"slots": [slot]})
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
            res.action = i
            self.alert("voice_identity_needed", "review", (f"intent.{i}",))
            self._reply("chat.verify_needed", language, res)
            return
        super()._act(o, language, res)

    def _urgent_offer(self, language: str, res: TurnResult) -> None:
        today = self.today()
        slots = free_slots(self.conn, {"date": today.isoformat()}, today, limit=1)
        if slots and self._offer_slot(slots[0], language, res, "escalated_urgent"):
            return
        res.action = "escalated_urgent"
        self.alert("urgent_callback_today", "urgent", ("chat.urgent_no_same_day_slot",))
        self._reply("chat.urgent_call_today", language, res)

    def _do_constrained(self, c: tuple[str, Any], language: str, res: TurnResult) -> None:
        if c[0] == "slot":
            # Voice has no identity form yet: staff confirm the booking (identity first).
            res.action = "slot_chosen"
            self.alert("voice_booking_request", "review",
                       ("voice.booking_request", f"slot:{c[1].get('slot_id', '')}"))  # fmt: skip
            self._reply("voice.booking_handoff", language, res)
            return
        super()._do_constrained(c, language, res)

    def _reask(self, offer, repeat: bool, language: str, res: TurnResult) -> None:  # noqa: ANN001
        if not repeat and offer and offer[0] == "slots" and offer[1].get("slots"):
            res.action = "reask"
            if self._offer_slot(offer[1]["slots"][0], language, res, "reask"):
                return
        super()._reask(offer, repeat, language, res)
