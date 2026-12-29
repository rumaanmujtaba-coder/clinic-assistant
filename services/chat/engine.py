"""Patient AI chat turn engine (Phase 6 part 2b, ADR 0023; design-doc §4).

For every patient message, in this order of authority:

1. The message is stored in the transcript (Postgres only; never logged, H11-C6) and its
   language/script is detected in code (`detect_language`; English -> EN forms, anything with
   Urdu script, Devanagari or Roman Urdu -> UR forms).
2. Safety, three model calls in parallel with the rules acting first:
   - red-flag rules (sentence + whole message, H01-C7) act at once, then classifier v5 can only
     raise (rules ∪ classifier, `EscalationService.process_turn_union`);
   - guard B v3 (`InboundSafetyService`; blocked + health content -> nurse review, suicidality ->
     emergency path);
   - intent (`IntentClassifier`, short constrained output).
   All three go through the client-side limiter (safety calls first, H18-C5).
3. If the session route is above ROUTINE (now or earlier: the latch is rebuilt from the
   conversation's escalation rows) or guard B did not say `safe`, the AI does nothing more: the
   escalation / refusal / hand-off templates already went out through the gate, and staff are
   alerted. Under human takeover only the rules run (staff see any escalation; the gate refuses
   every AI send while a human holds the chat).
4. Otherwise the intent selects an action: show free times (system data) / ask for identity
   verification / list the verified patient's own appointments / an approved FAQ passage /
   ask staff to join / pass a clinical question to the clinic team / goodbye / the menu.
5. Every reply is an approved template through the ONE outbound gate (rule 1); the transport
   records it in patient_messages + the transcript only after the gate passed it.
6. Any failure (model fault, unparseable intent, database or gate error) -> safe hand-off:
   `safety.handoff_offer` and a front-desk alert. The front desk itself never depends on this.

The intent's slots are closed values used only to filter database queries; nothing a model wrote
is ever shown to the patient.

Phase 8 (ADR 0024, owner decisions A and B, 2026-12-07):
- A. After an escalation, by route (nothing is ever lowered; every escalation stays recorded and
  visible to staff): EMERGENCY -> unchanged (emergency template, alerts, hand-off; the AI does
  nothing more). URGENT -> the urgent notice + staff alert (escalation service), then on the turn
  it is raised the earliest same-day appointment (system data) or, if none, "a staff member will
  call you today" + a front-desk alert; later turns continue for admin tasks. NURSE REVIEW ->
  nurse flag, and the conversation continues normally.
- B. Constrained replies: a message that is EXACTLY one option the assistant just offered
  (recorded in `chat_offers`: a slot number, an intake option, the one-time code after the
  verification prompt; the staff keyword as before) is handled like a button press, without
  guard B or the intent model. The red-flag rules still run on it, with the session context.
  Anything else goes through the full pipeline (`services.intake.flow.normalise_reply`).
- Guard B flag WITHOUT health content (owner decision, ADR 0023 §8): re-ask with the current menu
  or options (the same approved template); the second consecutive flagged message -> staff
  hand-off. Health content + flag is unchanged (refusal + nurse review); guard error -> hand-off.
- Widened constrained replies (ADR 0024 §2.1): a closed list of acknowledgement / ordinal /
  option-number variants, accepted only when it maps to exactly one offered option.
- Structured intake (report_symptoms): onset, severity, history as numbered templates; the
  answers become a DRAFT triage result (`triage-proposal-v1`, never below the escalation floor)
  for the nurse console. The patient never sees the level.

E-z / T-17 / T-15 (owner manual test 2026-12-23):
- The intake also starts when THIS message's own route (rules ∪ classifier, `ctx.turn_route`) is
  nurse review or urgent, verified or not, chat and calls; never on an emergency latch (the
  staff-will-reply path stands), never while staff hold the conversation, never twice in one
  conversation, never when guard B is down (the hand-off stands). A guard B flag with health
  content then gets the intake questions instead of the refusal text (alerts and nurse review
  unchanged). The draft of an unverified conversation has patient_id NULL, intake_ref = the
  conversation; the console links it to the patient once the conversation is verified.
- Order, one open offer at a time: an urgent message gets the urgent notice, then the same-day
  offer (not verified: "to book a same-day appointment, please verify your identity", T-15),
  and the intake waits (complaint recorded) until the booking or the next message that is not
  an admin request; no same-day time -> "staff will call today" and the questions at once. An
  admin request on a nurse-review message is served first; the questions follow likewise.

A-11 (owner manual test 2026-12-23, 15:48 PKT): an intake option ("2" -> "It is moderate.") is a
health statement the clinic asked for, and guard B flagged it, so the refusal replaced the next
question and the intake never finished. Now a guard B flag on an intake option is recorded,
alerted and sent to nurse review exactly as before (rule 2), but the patient gets the next
approved question, not the refusal; guard B down still hands off. An intake answer that raises
the route to urgent is recorded first; the same-day offer follows, then the remaining questions
(after the booking, on the next message, or at once if nothing is left open). An open intake
whose question is no longer on offer is resumed on the next message that is not an admin
request.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from services.api.log import log_event
from services.chat import typed_identity
from services.chat.intent import IntentOutcome
from services.chat.understanding import NluMixin, clarify_doctor_answer
from services.frontdesk.outbound import PgOutbound, _PgTransport
from services.frontdesk.scheduling import local_day_bounds
from services.intake import flow
from services.intake.urgency import URGENCY_VERSION, judge_answer
from services.safety.config import SafetyConfig
from services.safety.escalation import EscalationService, TurnContext
from services.safety.gate import GateDecision, OutboundMessage, SessionContext
from services.safety.inbound import InboundSafetyService, InboundVerdict
from services.safety.normalise import detect_language
from services.safety.pg import (
    PgEscalationStore,
    PgSystemData,
)
from services.safety.ports import Alert, AuditEntry
from services.safety.provenance import (
    PatientText,
    ProvenanceError,
    appointment_slots,
    emergency_slots,
)
from services.safety.redflag.engine import (
    ClassifierOutcome,
    ClassifierStatus,
    EscalationLatch,
    RedFlagResult,
    Route,
)
from services.speech.drugnames.transcript import annotate as drug_annotate

SEVERITY_ROUTE = {"review": Route.NURSE_REVIEW, "urgent": Route.URGENT_REVIEW,
                  "emergency": Route.EMERGENCY}  # fmt: skip
SPECIALTY_DB = {"gp": "general_practice", "medicine": "general_practice"}
FAQ = {
    "faq_hours": "faq.hours",
    "faq_services": "faq.services",
    "faq_preparation": "faq.preparation",
    "faq_location": "faq.location",
    "faq_fees": "faq.fees",
}
CLINICAL = {"report_symptoms", "medication_question", "medication_refill_request",
            "lab_result_query"}  # fmt: skip
NEEDS_IDENTITY = {"reschedule_appointment", "cancel_appointment", "verify_identity"}
ADMIN = {"book_appointment", "reschedule_appointment", "cancel_appointment", "verify_identity",
         "request_human", "goodbye", *FAQ,
         "list_appointments", "choose_option", "repeat"}  # fmt: skip  # ADR 0040
STAFF_WORDS = {"staff", "0", "human", "person", "operator", "عملہ", "स्टाफ़"}
# Owner decision 2026-12-22 (ADR 0031): the classifier and guard B see EVERY patient message. A
# closed keyword / button is shown to them as fixed English text (like ADR 0030 §6 on calls).
STAFF_TEXT = "I would like to speak to a member of staff."
# C-2 (owner 2026-12-22): after an emergency, a message with no advice of its own gets this
# approved notice ("staff will reply here shortly; if this is an emergency call 1122 / 115").
STAFF_WILL_REPLY = "chat.staff_will_reply"
# Rate limit: not repeated while it is still the latest assistant message and younger than this
# (the patient's screen already shows it right above their message). Never silence otherwise.
STAFF_WILL_REPLY_EVERY_S = 30
# T-15 (owner 2026-12-23): urgent route, patient not verified: "to book a same-day appointment,
# please verify your identity" (falls back to chat.urgent_same_day_offered until approved).
URGENT_VERIFY = "chat.urgent_verify_for_same_day"
# C-a / C-b (owner chat test 2026-12-23, ADR 0038 §1-2): identity typed into the chat starts the
# verification in code ("if the details match, a code was sent"; falls back to chat.verify_needed
# until approved), and the verification prompt is never repeated more than VERIFY_PROMPT_CAP
# times in a row: then a person is offered and the front desk is alerted.
VERIFY_CODE_SENT = "chat.verify_code_sent"
VERIFY_KEYS = ("chat.verify_needed", VERIFY_CODE_SENT)
VERIFY_PROMPT_CAP = 2
# C-c (ADR 0038 §3): a symptom message whose own route is routine is OFFERED the intake (yes /
# no); the questions start only on "yes" (an admin remark such as "my blood group is A" is not
# a complaint). Until approved: the clinic team gets the message (clinical hand-off, nurse alert).
INTAKE_OFFER = "chat.intake_offer"
# U-1 (owner call test 2026-12-24, ADR 0038 §6): "cancel / change an appointment" lists ALL the
# verified patient's upcoming appointments (date, time, doctor; at most APPT_PAGE at a time, "next"
# for more), the patient picks one (button, number, key or voice), it is read back and confirmed.
# One appointment: its read-back directly.
APPT_PAGE = 3
APPT_INTENT_ACTION = {"cancel_appointment": "cancel", "reschedule_appointment": "change"}
NEXT_REPLIES = frozenset({"next", "more", "next please", "more please", "9", "agla", "agle",
                          "aur", "mazeed", "اگلا", "اگلے", "مزید", "اور",
                          "अगला", "और"})  # fmt: skip


# -- models -------------------------------------------------------------------------------------
@dataclass
class ChatModels:
    """The three per-channel model wrappers (one SharedModelClient). Any may be None (endpoint
    unavailable): the engine then fails safe exactly as on a model fault."""

    classifier: Any | None
    inbound: Any | None
    intent: Any | None


class _DownClassifier:
    def classify(self, text: str, history=()) -> ClassifierOutcome:  # noqa: ANN001
        return ClassifierOutcome(ClassifierStatus.UNAVAILABLE, model_id="shared:qwen-chat",
                                 prompt_version="unavailable")  # fmt: skip


class _Fixed:
    """Hands InboundSafetyService a verdict computed in parallel (one guard B call per turn)."""

    def __init__(self, v: InboundVerdict) -> None:
        self.v = v

    def check(self, text: object) -> InboundVerdict:
        return self.v


def _down_verdict() -> InboundVerdict:
    return InboundVerdict("error", "unavailable", None, "shared:qwen-chat")


# -- transcript transport -----------------------------------------------------------------------
class ChatOutbound(PgOutbound):
    """PgOutbound with a `chat` transport: after the gate passed a message, it is recorded in
    patient_messages (gate record) AND the conversation transcript, in one transaction."""

    def __init__(self, conn: psycopg.Connection, conversation_id: uuid.UUID,
                 config: SafetyConfig | None = None, channel: str = "chat") -> None:  # fmt: skip
        super().__init__(conn, config)
        self.conversation_id = conversation_id
        self.sender.transports[channel] = self.transport_for(channel)

    def transport_for(self, channel: str) -> _ChatTransport:
        return _ChatTransport(self, channel)


class _ChatTransport(_PgTransport):
    def __init__(self, owner: ChatOutbound, channel: str = "chat") -> None:
        super().__init__(owner, channel)

    def deliver(self, recipient: str, text: str, *, message_id: str) -> None:
        p = self.owner._pending[message_id]
        with self.owner.conn.transaction():
            super().deliver(recipient, text, message_id=message_id)
            self.owner.conn.execute(
                "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, "
                "template_key, patient_message_id) VALUES (%s, 'assistant', %s, %s, %s)",
                (self.owner.conversation_id, text, p.template_key, message_id),
            )


# -- conversation -------------------------------------------------------------------------------
@dataclass
class Conversation:
    id: uuid.UUID
    ref: str
    language: str
    patient_id: uuid.UUID | None
    mode: str
    channel: str = "chat"  # chat | voice (ADR 0026: a call is a conversation too)


def token_sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_conversation(
    conn: psycopg.Connection, language: str, channel: str = "chat"
) -> tuple[Conversation, str]:
    token = secrets.token_urlsafe(32)
    ref = f"{channel}:" + secrets.token_hex(16)
    cid = conn.execute(
        "INSERT INTO clinic.chat_conversations (ref, token_sha256, language, channel) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (ref, token_sha(token), language, channel),
    ).fetchone()[0]
    return Conversation(cid, ref, language, None, "ai", channel), token


def load_conversation(
    conn: psycopg.Connection, *, token: str | None = None, conversation_id: uuid.UUID | None = None
) -> Conversation | None:
    if token is None and conversation_id is None:
        return None
    r = conn.execute(
        "SELECT c.id, c.ref, c.language, c.patient_id, m.mode, c.channel "
        "FROM clinic.chat_conversations c "
        "JOIN clinic.chat_conversation_mode m ON m.id = c.id "
        "WHERE (%(t)s::text IS NOT NULL AND c.token_sha256 = %(t)s) "
        "OR (%(t)s::text IS NULL AND c.id = %(i)s)",
        {"t": token_sha(token) if token is not None else None, "i": conversation_id},
    ).fetchone()
    return Conversation(*r) if r else None


@dataclass
class TurnResult:
    messages: list[dict[str, Any]] = field(default_factory=list)
    ui: dict[str, Any] | None = None
    route: str = "routine"
    action: str = "none"


def _lang(text: str, fallback: str) -> str:
    if not any(ch.isalpha() for ch in text or ""):
        return fallback  # a key press / digits carry no language: keep the conversation's
    try:
        return "en" if detect_language(text) == "en" else "ur"
    except Exception:  # noqa: BLE001
        return fallback


class ChatEngine(NluMixin):
    channel = "chat"  # the voice brain (services.voice.brain) is this engine with channel voice

    def __init__(
        self,
        conn: psycopg.Connection,
        conv: Conversation,
        models: ChatModels | None,
        *,
        verified_patient_id: uuid.UUID | None = None,
        today: Callable[[], dt.date] = dt.date.today,
    ) -> None:
        self.conn = conn
        self.conv = conv
        self.models = models or ChatModels(None, None, None)
        self.verified = verified_patient_id if verified_patient_id == conv.patient_id else None
        self.out = self.make_outbound(conn, conv)
        self.today = today
        # How the caller gave the current turn when it was not spoken / sent as chat: "typed" on
        # the browser call (ADR 0036). Stored with the patient line for staff; never acted on.
        self.input_method: str | None = None

    def make_outbound(self, conn: psycopg.Connection, conv: Conversation) -> ChatOutbound:
        return ChatOutbound(conn, conv.id, channel=self.channel)

    def template_for(self, key: str) -> str:
        """The template used on this channel for a chat template key (voice maps the screen
        templates to spoken ones)."""
        return key

    # -- context --------------------------------------------------------------------------------
    def _ctx(self, language: str) -> TurnContext:
        session = SessionContext(self.conv.ref, self.verified, self.conv.mode == "human")
        ctx = TurnContext(session, self.channel, language, self.conv.ref,
                          patient_id=self.conv.patient_id)  # fmt: skip
        latch = EscalationLatch()
        for sev, codes in self.conn.execute(
            "SELECT severity, reason_codes FROM clinic.escalations WHERE conversation_ref = %s",
            (self.conv.ref,),
        ).fetchall():
            latch.update(SEVERITY_ROUTE.get(sev, Route.EMERGENCY))
            ctx.seen_codes |= set(codes)
        ctx.latch = latch
        ctx.message_ref = f"{self.conv.ref}:msg:{self._last_patient_id()}"
        ctx.history = [
            r[0]
            for r in self.conn.execute(
                "SELECT body_text FROM clinic.chat_messages WHERE conversation_id = %s "
                "AND role = 'patient' AND NOT asr_suspect ORDER BY id",
                (self.conv.id,),
            ).fetchall()
        ][:-1]  # earlier FINAL patient turns (the new one is appended by the rules step)
        return ctx

    def _escalation(self) -> EscalationService:
        return EscalationService(PgEscalationStore(self.conn), self.out.alerts, self.out.sender,
                                 self.out.config, self.out.audit)  # fmt: skip

    def _new_messages(self, after_id: int) -> list[dict[str, Any]]:
        return messages(self.conn, self.conv.id, after_id)

    def _last_id(self) -> int:
        r = self.conn.execute(
            "SELECT COALESCE(max(id), 0) FROM clinic.chat_messages WHERE conversation_id = %s",
            (self.conv.id,),
        ).fetchone()
        return int(r[0])

    def send(self, key: str, language: str, slots: dict | None = None) -> GateDecision:
        try:
            return self.out.sender.send(
                OutboundMessage(
                    channel=self.channel,
                    language=language,
                    template_key=self.template_for(key),
                    slots=slots or {},
                    session=SessionContext(
                        self.conv.ref, self.verified, self.conv.mode == "human"
                    ),  # fmt: skip
                    recipient=self.conv.ref,
                    patient_id=self.conv.patient_id,
                )
            )
        except Exception:  # noqa: BLE001 - the gate fails closed; the caller hands off
            return GateDecision(False, "chat.send_error")

    def alert(self, kind: str, severity: str, codes: tuple[str, ...],
              audience: str = "front_desk") -> None:  # fmt: skip
        try:
            self.out.alerts.alert(Alert(kind, audience, severity, self.conv.ref,
                                        self.conv.patient_id, codes))  # fmt: skip
        except Exception:  # noqa: BLE001
            log_event("chat.alert_failed", reason_code=kind)

    def handoff(self, language: str, reason: str) -> None:
        """Safe hand-off: a person is offered and the front desk is told (never silence)."""
        self.alert("chat_ai_unavailable", "review", (reason,))
        self.send("safety.handoff_offer", language)

    def welcome(self) -> None:
        if not self.send("chat.welcome", self.conv.language).allowed:
            self.handoff(self.conv.language, "chat.welcome_blocked")

    # -- one patient turn -----------------------------------------------------------------------
    def _turn_language(self, text: str) -> str:
        """Reply language of one turn. Chat: each message's own language (ADR 0023 §2 step 1).
        The voice brain overrides this: a call stays in the chosen language (V-7)."""
        return _lang(text, self.conv.language)

    def turn(self, text: str, *, advised: frozenset[str] = frozenset()) -> TurnResult:
        """`advised`: advice already given for this message (a call's partials, S-1)."""
        self._advised = set(advised)
        self._turn_ctx_advised: set[str] = set()
        before = self._last_id()
        # C-a (ADR 0038 §1): identity details are found in code BEFORE anything is stored or
        # sent to a model; the transcript keeps the message with them replaced by placeholders.
        self._typed = self._find_identity(text)
        stored = self._typed.redacted if self._typed is not None else text
        # Drug-name correction for STAFF (ADR 0029 §6): stored with the line, never sent to the
        # patient; the rules, classifier and intent below keep reading the original `text`.
        dn = drug_annotate(stored, conn=self.conn, verified_patient_id=self.verified)
        mid = self.conn.execute(
            "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, drug_names, "
            "input_method) VALUES (%s, 'patient', %s, %s, %s) RETURNING id",
            (self.conv.id, stored, Jsonb(dn), self.input_method),
        ).fetchone()[0]
        self._audit_drug_names(mid, dn)
        language = self._turn_language(text)
        res = TurnResult()
        try:
            self._turn(text, language, res)
        except Exception:  # noqa: BLE001 - any fault: a person, never silence
            log_event("chat.turn_error", reason_code="chat.turn_error")
            res.action = "handoff"
            self.handoff(language, "chat.turn_error")
        res.messages = self._new_messages(before)
        return res

    def _find_identity(self, text: str) -> typed_identity.TypedIdentity | None:
        try:
            offer = self._current_offer()
            return typed_identity.parse(text, verify_open=bool(offer and offer[0] == "verify"),
                                        today=self.today())  # fmt: skip
        except Exception:  # noqa: BLE001 - parse never raises; if it did: no identity found
            return None

    def _turn(self, text: str, language: str, res: TurnResult) -> None:
        ctx = self._ctx(language)
        ctx.advised |= getattr(self, "_advised", set())
        self._turn_ctx_advised = ctx.advised  # the same set: what this message was advised
        esc = self._escalation()
        pt = PatientText(text)
        m = self.models
        typed = getattr(self, "_typed", None)
        self._nlu_provider: str | None = None
        self._appt_hint = None
        if self.conv.mode == "human":
            # Staff hold the conversation: continuous red-flag monitoring (owner 2026-12-22,
            # ADR 0031): rules ∪ classifier and guard B, alerts only. Never an auto-reply.
            # C-a: identity details never reach a model (the redacted text does).
            self._monitor(text, pt, ctx, esc, model_text=typed.redacted if typed else text)
            res.route = ctx.latch.route.name.lower()
            res.action = "human"
            return
        if typed is not None:
            self._identity_typed(text, typed, pt, ctx, esc, language, res)
            return
        if _staff_word(text):
            # A closed keyword (like DTMF "0"), matched exactly in code (ADR 0023 §2). The rules
            # run on it; the classifier and guard B see the fixed text (alerts only). C-7: it is
            # ALWAYS acknowledged and queued for staff, also after an escalation; an emergency
            # message still gets its advice first.
            self._monitor(text, pt, ctx, esc, model_text=STAFF_TEXT)
            res.route = ctx.latch.route.name.lower()
            self._request_human(language, res, ctx)
            return
        offer = self._current_offer()
        constrained = self._match(text, offer)
        if constrained is not None:
            # Decision B: a button-equivalent reply. The rules run on what was sent; the
            # classifier and guard B on the option's fixed text (ADR 0031; calls ADR 0030 §6).
            before = ctx.latch.route
            guard_b, stop = self._constrained_safety(text, constrained, offer, pt, ctx, esc,
                                                     language, res)  # fmt: skip
            res.route = ctx.latch.route.name.lower()
            if self._after_escalation(ctx, language, res):
                return
            if stop:
                return
            self._audit_constrained(constrained, guard_b)
            if ctx.latch.route == Route.URGENT_REVIEW and before < Route.URGENT_REVIEW:
                if constrained[0] == "intake":
                    # A-11: the answer is kept first; the remaining questions follow the
                    # same-day offer (after the booking or on the next message), or at once
                    # when nothing is left open.
                    if self._intake_record(*constrained[1]) is None:
                        self._intake_close(language, res, reply=False)
                    if not self._urgent_offer(language, res) and res.action != "handoff":
                        nxt = self._intake_next()
                        if nxt is not None:
                            self._ask(nxt, language, res)
                    return
                self._urgent_offer(language, res)
                return
            self._do_constrained(constrained, language, res)
            return
        before = ctx.latch.route
        last = self._last_assistant()
        # ADR 0040: ONE understanding call (intent + entities + references) with the call state
        # (question, options offered as ids + labels, doctors); built here, outside the pool.
        state = (self._nlu_state(offer, last, text)
                 if getattr(m.intent, "understands", False) else None)  # fmt: skip
        kw = {"state": state} if state is not None else {}
        self._nlu_text = text
        with ThreadPoolExecutor(max_workers=2) as pool:  # model calls only; no DB in the pool
            f_guard = pool.submit(m.inbound.check, text) if m.inbound else None
            f_intent = (
                pool.submit(
                    m.intent.classify, text, last_assistant=last, today=self.today(), **kw
                )  # fmt: skip
                if m.intent
                else None
            )
            e_out = esc.process_turn_union(pt, ctx, m.classifier or _DownClassifier())
            verdict = f_guard.result() if f_guard else _down_verdict()
            intent = f_intent.result() if f_intent else None
        inbound = InboundSafetyService(_Fixed(verdict), self.out.sender, self.out.alerts,
                                       self.out.audit, esc)  # fmt: skip
        # E-z / T-17 (owner 2026-12-23): this message's OWN route is nurse review or urgent ->
        # the intake questions start, verified or not (never on an emergency latch, never twice
        # in one conversation). Guard B down -> the hand-off stands and no intake starts.
        flagged = verdict.label in ("unsafe", "controversial")
        intake_due = verdict.label != "error" and self._auto_intake_due(ctx)
        # C-1: no refusal once the emergency / urgent advice went out for this message; and no
        # "I can't help with that here" right before the intake questions (alerts and the nurse
        # review are unchanged: reply=False only silences the refusal text).
        in_out = inbound.handle(pt, ctx, health_reasons=e_out.health_reasons,
                                reask_without_health=not ctx.advice_fired and not intake_due,
                                reply=not (intake_due and flagged))  # fmt: skip
        repeat = self._record_guard_flag(verdict, in_out, bool(e_out.health_reasons))
        self._record_checks(e_out, verdict, "message")
        res.route = ctx.latch.route.name.lower()
        if self._after_escalation(ctx, language, res):
            return
        urgent_new = ctx.latch.route == Route.URGENT_REVIEW and before < Route.URGENT_REVIEW
        # T-15: a flagged symptom message whose urgent advice went out still gets the same-day
        # offer (the refusal was silenced by the advice, C-1); guard B down still ends here.
        if not in_out.proceed and not (flagged and (intake_due or urgent_new)):
            res.action = "escalated_urgent" if ctx.advice_fired else in_out.action
            if in_out.action == "reask":
                self._reask(offer, repeat, language, res)
            return
        if intake_due:
            self._intake_mark()  # the complaint is this message; the questions follow
        if urgent_new:
            offered = self._urgent_offer(language, res)  # decision A: same-day offer
            if intake_due and not offered and res.action == "escalated_urgent":
                # no same-day time (staff call today): nothing else is offered -> ask now.
                # With a same-day offer open, the questions wait for the booking or the next
                # message (one open offer at a time).
                self._ask(flow.QUESTIONS[0], language, res)
            return
        if intake_due and (
            not in_out.proceed or intent is None or intent.status != "ok"
            or (intent.intent or "other") not in ADMIN
        ):  # fmt: skip
            if in_out.proceed and intent is not None and intent.status == "ok":
                self._audit_intent(intent)  # rule 4: the model call is traceable either way
            self._ask(flow.QUESTIONS[0], language, res)
            return
        if intent is None or intent.status != "ok":
            res.action = "handoff"
            self.handoff(language, f"intent.{intent.status if intent else 'unavailable'}")
            return
        self._audit_intent(intent)
        pending = offer if offer and offer[0] == "intake" else None
        nxt = self._intake_next() if pending is None else None
        if nxt is not None and (intent.intent or "other") not in ADMIN:
            # E-z / A-11: an open intake whose next question is not on offer (deferred behind an
            # admin request or a same-day offer, or interrupted) is asked on the next message
            # that is not an admin request.
            self._ask(nxt, language, res)
            return
        if pending and (intent.intent or "other") not in ADMIN:
            # C-d (ADR 0038 §3): free text while an intake question waits is not an answer
            # ("hello" was taken as the onset). The question is asked once more; only a second
            # reply that is not an option is recorded as unknown (uncertainty raises the
            # proposal) and the intake moves on.
            q = {x.key: x for x in flow.QUESTIONS}.get(pending[1].get("question"))
            if q is not None and not pending[1].get("reasked"):
                self._ask(q, language, res, reasked=True)
                if res.action == "intake":
                    res.action = "intake_reask"
                return
            self._intake_answer(pending[1]["question"], None, language, res)
            return
        if pending:
            self._intake_close(language, res, reply=False)  # an admin request ends the intake
        if self._nlu_act(intent, offer, language, res, state):
            return  # ADR 0040: a reference, a clarifying question, out of scope, abuse, repeat
        self._act(intent, language, res)

    # -- after an emergency (owner 2026-12-22: S-1, C-1, C-2) ------------------------------------
    def _after_escalation(self, ctx: TurnContext, language: str, res: TurnResult) -> bool:
        """With an EMERGENCY open the AI does nothing more (decision A), but the patient is
        never left in silence: this message's emergency / urgent advice already went out (S-1),
        or the approved "staff will reply here shortly; emergency 1122 / 115" notice is sent
        (C-2, rate-limited). Returns True if the turn ends here."""
        if ctx.latch.route < Route.EMERGENCY:
            return False
        res.action = "escalated"
        if not ctx.advice_fired:
            self._staff_will_reply(language, res, ctx)
        return True

    def _staff_will_reply(self, language: str, res: TurnResult, ctx: TurnContext) -> None:
        r = self.conn.execute(
            "SELECT template_key, now() - created_at < make_interval(secs => %s) "
            "FROM clinic.chat_messages WHERE conversation_id = %s AND role <> 'patient' "
            "ORDER BY id DESC LIMIT 1",
            (STAFF_WILL_REPLY_EVERY_S, self.conv.id),
        ).fetchone()
        if r and r[0] == self.template_for(STAFF_WILL_REPLY) and r[1]:
            res.action = "escalated_notice_recent"
            return
        sev = "emergency" if ctx.latch.route >= Route.EMERGENCY else "review"
        self.alert("patient_waiting", sev, ("chat.message_after_escalation",))
        d = self.send(STAFF_WILL_REPLY, language, emergency_slots(self.out.config))
        if not d.allowed:
            # Not approved yet / blocked: the approved AI-unavailable hand-off carries the same
            # "if this is an emergency, call …" (never silence, never unapproved text).
            self.send("safety.ai_unavailable_handoff", language, emergency_slots(self.out.config))
        res.action = "escalated_notice"

    # -- continuous red-flag monitoring (owner decision 2026-12-22, ADR 0031) -------------------
    def _monitor(self, text: str, pt: PatientText, ctx: TurnContext, esc: EscalationService,
                 *, model_text: str) -> None:  # fmt: skip
        """Rules on what was sent; classifier ∪ and guard B on `model_text`. Alerts only: a
        guard flag with health content -> nurse review, otherwise an info alert; never a
        refusal. Escalation advice still goes out unless staff hold the conversation."""
        m = self.models
        mpt = pt
        rules_out = None
        if model_text != text:
            rules_out = esc.process_turn(pt, ctx)  # the rules on what was actually sent
            mpt = PatientText(model_text)
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(m.inbound.check, model_text) if m.inbound else None
            e_out = esc.process_turn_union(mpt, ctx, m.classifier or _DownClassifier(),
                                           model_text_only=model_text != text)  # fmt: skip
            v = f.result() if f else _down_verdict()
        inbound = InboundSafetyService(_Fixed(v), self.out.sender, self.out.alerts,
                                       self.out.audit, esc)  # fmt: skip
        inbound.handle(mpt, ctx, health_reasons=e_out.health_reasons, reply=False)
        self._record_checks(e_out, v, "message" if model_text == text else (
            "redacted" if getattr(self, "_typed", None) is not None else "fixed_text"),
            rules_route=rules_out.result_route if rules_out is not None else None)  # fmt: skip
        self.out.audit.write(
            AuditEntry(
                actor_type="service", actor_id=f"{self.channel}.monitor",
                action=f"{self.channel}.monitor", entity_type="chat_conversation",
                entity_id=str(self.conv.id), patient_id=self.conv.patient_id,
                details={"guard_b": v.label, "route": ctx.latch.route.name.lower(),
                         "mode": self.conv.mode},
            )
        )  # fmt: skip

    # -- guard B flags without health content (owner decision 2026-12-07, ADR 0023 §8) ----------
    def _record_guard_flag(self, v: InboundVerdict, in_out: Any, health: bool) -> bool:
        """Record an unsafe/controversial verdict (label only) on this patient message. Returns
        True if the PREVIOUS patient message of this conversation was flagged too (two
        consecutive guard B flags)."""
        if v.label not in ("unsafe", "controversial"):
            return False
        msg = self._last_patient_id()
        action = {"reask": "reask", "handoff": "handoff"}.get(
            in_out.action, "refusal_nurse" if health else "none")  # fmt: skip
        self.conn.execute(
            "INSERT INTO clinic.chat_guard_flags (conversation_id, chat_message_id, label, "
            "health, action) VALUES (%s, %s, %s, %s, %s)",
            (self.conv.id, msg, v.label, health, action),
        )
        prev = self.conn.execute(
            "SELECT EXISTS (SELECT 1 FROM clinic.chat_guard_flags f WHERE f.conversation_id = %s "
            "AND f.chat_message_id = (SELECT max(id) FROM clinic.chat_messages WHERE "
            "conversation_id = %s AND role = 'patient' AND NOT asr_suspect AND id < %s))",
            (self.conv.id, self.conv.id, msg),
        ).fetchone()[0]
        return bool(prev)

    def _reask(self, offer: tuple[str, dict] | None, repeat: bool, language: str,
               res: TurnResult) -> None:  # fmt: skip
        """Guard B flagged a message with no health content: re-ask with the CURRENT menu or
        options (the same approved template), never a refusal. The second consecutive flag ->
        staff hand-off (front-desk alert + `safety.handoff_offer`)."""
        if repeat:
            res.action = "handoff"
            self.alert("chat_guard_repeat", "review", ("inbound.repeat_flag",))
            self.send("safety.handoff_offer", language)
            return
        res.action = "reask"
        kind, payload = offer if offer else ("menu", {})
        if kind == "intake":
            q = {x.key: x for x in flow.QUESTIONS}.get(payload.get("question"))
            if q is not None:
                self._ask(q, language, res)
                if res.action == "intake":
                    res.action = "reask"
                return
        if kind == "slots" and payload.get("slots"):
            self._reply("chat.slots_offered", language, res)
            if res.action == "reask":
                res.ui = {"kind": "slots", "slots": payload["slots"]}
                self._offer("slots", {"slots": payload["slots"]})
            return
        if kind == "verify":
            self._verify_prompt(language, res)
            return
        if kind in ("cancel_confirm", "change_confirm") and payload.get("appointment_id"):
            # ADR 0040: the same read-back again (it used to fall back to the menu)
            ask = self._cancel_confirm if kind == "cancel_confirm" else self._change_confirm
            ask(payload["appointment_id"], language, res)
            res.action = "reask" if res.action == kind else res.action
            return
        if kind == "clarify_doctor":
            pid = payload.get("provider_id")
            name = next((d.name for d in self._doctors() if d.id == pid), None)
            if name and self._send_clarify_doctor(pid, name, language, res):
                self._offer(kind, payload)
                return
        self._reply("chat.menu", language, res)
        if res.action == "reask":
            res.ui = {"kind": "menu"}

    # -- decision B: offers and constrained replies ---------------------------------------------
    def _current_offer(self) -> tuple[str, dict] | None:
        """The offer attached to the LAST assistant message, if any."""
        r = self.conn.execute(
            "SELECT o.kind, o.payload FROM clinic.chat_offers o WHERE o.conversation_id = %s "
            "AND o.chat_message_id = (SELECT max(id) FROM clinic.chat_messages "
            "WHERE conversation_id = %s AND role = 'assistant') ORDER BY o.id DESC LIMIT 1",
            (self.conv.id, self.conv.id),
        ).fetchone()
        return (r[0], r[1]) if r else None

    def _offer(self, kind: str, payload: dict) -> None:
        mid = self.conn.execute(
            "SELECT max(id) FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'assistant'",
            (self.conv.id,),
        ).fetchone()[0]
        if mid is not None:
            self.conn.execute(
                "INSERT INTO clinic.chat_offers (conversation_id, chat_message_id, kind, payload) "
                "VALUES (%s, %s, %s, %s)",
                (self.conv.id, mid, kind, Jsonb(payload)),
            )

    def _audit_drug_names(self, message_id: int, dn: dict) -> None:
        """Rule 4 for the (deterministic) correction: versions, sources, formulary ids, counts.
        No transcript text in the audit entry (H11-C6). Never raises."""
        try:
            ms = dn.get("mentions", [])
            self.out.audit.write(
                AuditEntry(
                    actor_type="service",
                    actor_id="speech.drugnames",
                    action="transcript.drug_names",
                    entity_type="chat_message",
                    entity_id=str(message_id),
                    patient_id=self.conv.patient_id,
                    details={
                        "channel": self.channel,
                        "unavailable": bool(dn.get("unavailable")),
                        "algorithm_version": dn.get("algorithm_version"),
                        "lexicon_sha256": dn.get("lexicon_sha256"),
                        "patient_list_used": dn.get("patient_list_used", False),
                        "mentions": [
                            {
                                "action": m["action"],
                                "formulary_ids": m["formulary_ids"],
                                "source": m["source"],
                                "method": m["method"],
                            }  # fmt: skip
                            for m in ms
                        ],
                    },
                )
            )
        except Exception:  # noqa: BLE001 - staff annotation only; the turn goes on
            log_event("chat.drug_names_audit_failed", reason_code="transcript.drug_names")

    def _constrained_safety(self, text: str, c: tuple[str, Any], offer: Any, pt: PatientText,  # noqa: ANN401
                            ctx: TurnContext, esc: EscalationService, language: str,
                            res: TurnResult) -> tuple[str, bool]:  # fmt: skip
        """Safety checks of a constrained reply: (guard B outcome for the audit, turn finished).
        Owner decision 2026-12-22 (ADR 0031, amends ADR 0024 §2 for chat; calls ADR 0030 §6):
        the red-flag rules run on what was sent, then the classifier + guard B on the OPTION
        TEXT; identifiers / codes never go to a model. The reply is the option's approved
        template unless they stop the turn."""
        rules_out = esc.process_turn(pt, ctx)
        opt = option_text(c)
        m = self.models
        if opt is None:
            self._record_checks(rules_out, None, "none", rules_route=rules_out.result_route,
                                skipped="identifier")  # fmt: skip
            return "skipped_identifier", False
        opt_pt = PatientText(opt)
        if c[0] == "intake":
            return self._intake_option_safety(c, opt, rules_out, ctx, esc, res)
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(m.inbound.check, opt) if m.inbound else None
            e_out = esc.process_turn_union(opt_pt, ctx, m.classifier or _DownClassifier(),
                                           model_text_only=True,
                                           model_input="option_text")  # fmt: skip
            v = f.result() if f else _down_verdict()
        self._record_checks(e_out, v, "option_text", rules_route=rules_out.result_route)
        inbound = InboundSafetyService(_Fixed(v), self.out.sender, self.out.alerts,
                                       self.out.audit, esc)  # fmt: skip
        in_out = inbound.handle(opt_pt, ctx, health_reasons=e_out.health_reasons,
                                reask_without_health=not ctx.advice_fired)  # fmt: skip
        repeat = self._record_guard_flag(v, in_out, bool(e_out.health_reasons))
        if ctx.latch.route >= Route.EMERGENCY:
            return v.label, True
        if not in_out.proceed:
            res.action = "escalated_urgent" if ctx.advice_fired else in_out.action
            if in_out.action == "reask":
                self._reask(offer, repeat, language, res)
            return v.label, True
        return v.label, False

    def _intake_option_safety(self, c: tuple[str, Any], opt: str, rules_out: Any,  # noqa: ANN401
                              ctx: TurnContext, esc: EscalationService,
                              res: TurnResult) -> tuple[str, bool]:  # fmt: skip
        """T-a (owner decision 2026-12-24, ADR 0040): an intake BUTTON answer is judged by the
        intake's deterministic urgency rules (services.intake.urgency), not by the classifier,
        which raised EMERGENCY on the bare option text ("It started today."). The rules already
        ran on what was sent; guard B still sees the option text. Everything here can only
        raise. Free text while a question waits never comes here (it takes the full pipeline).

        A-11 (owner 2026-12-23): the answer is a health statement the clinic asked for, so a
        guard B flag is recorded, alerted and sent to nurse review, but never replaces the next
        approved question. Guard B down still ends in the hand-off (fail closed)."""
        question, code = c[1]
        _, answers = self._intake_answers()
        u = judge_answer(self._intake_complaint(), answers, question, code)
        # Owner decision 2026-12-28: the URGENT rules ("severe, started today"; "severe,
        # pregnant") act live too: urgent notice, same-day offer, staff alert (ADR 0040 §7).
        if u.route > Route.ROUTINE:  # acts before any model is waited for (H01-C1)
            esc.handle(RedFlagResult(u.route, (), -1), ctx, source="rules",
                       reason_codes=list(u.reasons))  # fmt: skip
        v = self.models.inbound.check(opt) if self.models.inbound else _down_verdict()
        self._record_checks(rules_out, v, "option_text",
                            rules_route=max(rules_out.result_route, u.route))  # fmt: skip
        flagged = v.label in ("unsafe", "controversial")
        inbound = InboundSafetyService(_Fixed(v), self.out.sender, self.out.alerts,
                                       self.out.audit, esc)  # fmt: skip
        in_out = inbound.handle(PatientText(opt), ctx, health_reasons=("health.intake_answer",),
                                reply=not flagged)  # fmt: skip
        self._record_guard_flag(v, in_out, True)
        if ctx.latch.route >= Route.EMERGENCY:
            return v.label, True
        if not in_out.proceed and not flagged:
            res.action = "escalated_urgent" if ctx.advice_fired else in_out.action
            return v.label, True
        return v.label, False

    def _intake_complaint(self) -> str | None:
        """The patient's own words that started the open intake."""
        r = self.conn.execute(
            "SELECT m.body_text FROM clinic.intake_answers i JOIN clinic.chat_messages m "
            "ON m.id = i.chat_message_id WHERE i.conversation_id = %s "
            "AND i.question = 'complaint' ORDER BY i.id DESC LIMIT 1", (self.conv.id,),
        ).fetchone()  # fmt: skip
        return r[0] if r else None

    def _audit_constrained(self, c: tuple[str, Any],
                           guard_b: str = "skipped_constrained_reply") -> None:  # fmt: skip
        self.out.audit.write(
            AuditEntry(
                actor_type="service",
                actor_id="chat.constrained_reply",
                action="chat.constrained_reply",
                entity_type="chat_conversation",
                entity_id=str(self.conv.id),
                patient_id=self.conv.patient_id,
                details={
                    "kind": c[0],
                    "value": c[1] if c[0] != "otp" else "otp",
                    "guard_b": guard_b,
                    **({"urgency_rules": URGENCY_VERSION} if c[0] == "intake" else {}),
                },  # fmt: skip
            )
        )

    def _do_constrained(self, c: tuple[str, Any], language: str, res: TurnResult) -> None:
        kind, value = c
        if kind == "clarify_doctor":  # ADR 0040: "Did you mean Dr X?" yes / no
            self._clarify_doctor_answer(value[0], value[1], language, res)
            return
        if self._do_appointment_choice(c, language, res):
            return
        if kind == "slot":
            res.action = "slot_chosen"
            self._reply("chat.slots_offered", language, res)
            if res.action == "slot_chosen":
                res.ui = {"kind": "slots", "slots": [value]}
                if value.get("reschedule_of"):  # U-1: moving the appointment chosen earlier
                    res.ui["reschedule_of"] = value["reschedule_of"]
                self._offer("slots", {"slots": [value]})
        elif kind == "otp":
            res.action = "verify_identity"  # the code belongs in the verification form
            self._verify_prompt(language, res)
        elif kind == "intake":
            self._intake_answer(value[0], value[1], language, res)
        elif kind == "intake_offer":
            answer, complaint = value
            if answer == "yes":
                self._intake_mark(complaint)
                self._ask(flow.QUESTIONS[0], language, res)
            else:
                res.action = "intake_declined"
                self._task_done(language, res)

    # -- decision A: urgent route --------------------------------------------------------------
    def _urgent_offer(self, language: str, res: TurnResult) -> bool:
        """Earliest same-day appointment (system data), or a same-day call from staff. Returns
        True if an offer is left open (the same-day time). T-15 (owner 2026-12-23): a patient
        who has not verified is told that booking it needs their identity first (the slot
        button opens the verification, then books); until that template is approved, the
        approved same-day offer is used (it leads to the same verification on booking)."""
        today = self.today()
        slots = free_slots(self.conn, {"date": today.isoformat()}, today, limit=1)
        if slots:
            res.action = "escalated_urgent"
            if self.verified is None and self.send(URGENT_VERIFY, language).allowed:
                pass
            else:
                self._reply("chat.urgent_same_day_offered", language, res)
            if res.action == "escalated_urgent":
                res.ui = {"kind": "slots", "slots": slots}
                self._offer("slots", {"slots": slots})
                return True
            return False
        res.action = "escalated_urgent"
        self.alert("urgent_callback_today", "urgent", ("chat.urgent_no_same_day_slot",))
        self._reply("chat.urgent_call_today", language, res)
        if res.action == "handoff":
            return False
        res.action = "escalated_urgent"
        return False

    # -- intake ----------------------------------------------------------------------------------
    def _auto_intake_due(self, ctx: TurnContext) -> bool:
        """E-z / T-17 (owner 2026-12-23): THIS message's own route (rules ∪ classifier) is nurse
        review or urgent, the session is below an emergency (after an emergency ordinary
        messages get chat.staff_will_reply, ADR 0031), the AI holds the conversation, and no
        intake was started in this conversation yet (never a loop). Verified or not."""
        if self.conv.mode == "human" or ctx.latch.route >= Route.EMERGENCY:
            return False
        if ctx.turn_route not in (Route.NURSE_REVIEW, Route.URGENT_REVIEW):
            return False
        return not self.conn.execute(
            "SELECT EXISTS (SELECT 1 FROM clinic.intake_answers WHERE conversation_id = %s)",
            (self.conv.id,),
        ).fetchone()[0]

    def _intake_mark(self, message_id: int | None = None) -> None:
        """The intake starts: its complaint is the latest patient message, or the message the
        intake was offered for (C-c), as the source link."""
        self.conn.execute(
            "INSERT INTO clinic.intake_answers (conversation_id, question, chat_message_id) "
            "VALUES (%s, 'complaint', %s)",
            (self.conv.id, message_id or self._last_patient_id()),
        )

    def _intake_next(self) -> flow.Question | None:
        """The next question of an OPEN intake (complaint recorded, not completed) that is not
        the question on offer right now: deferred behind a same-day offer or an admin request,
        or interrupted (A-11). None when no intake is open or its question is on offer."""
        start, answers = self._intake_answers()
        if start is None:
            return None
        nxt = flow.next_question(answers)  # type: ignore[arg-type]
        if nxt is None:
            return None
        offer = self._current_offer()
        if offer and offer[0] == "intake" and offer[1].get("question") == nxt.key:
            return None
        return nxt

    def ask_deferred_intake(self, language: str) -> TurnResult:
        """After a booking (chat book endpoint, call booking): ask the open intake's next
        question, unless staff hold the conversation or an emergency is open."""
        res = TurnResult()
        if self.conv.mode == "human":
            return res
        nxt = self._intake_next()
        if nxt is None or self._ctx(language).latch.route >= Route.EMERGENCY:
            return res
        self._ask(nxt, language, res)
        return res

    def _intake_start(self, language: str, res: TurnResult) -> None:
        self._intake_mark()
        self._ask(flow.QUESTIONS[0], language, res)

    def _ask(self, q: flow.Question, language: str, res: TurnResult, *,
             reasked: bool = False) -> None:  # fmt: skip
        res.action = "intake"
        self._reply(q.template_key, language, res)
        if res.action == "intake":
            res.ui = {"kind": "options", "options": [o[0] for o in q.options.values()]}
            self._offer("intake", {"question": q.key, **({"reasked": True} if reasked else {})})

    def _intake_answers(self) -> tuple[int | None, dict[str, str | None]]:
        """Answers of the current (latest, not yet completed) intake."""
        rows = self.conn.execute(
            "SELECT id, question, answer_code FROM clinic.intake_answers "
            "WHERE conversation_id = %s ORDER BY id",
            (self.conv.id,),
        ).fetchall()
        start, answers = None, {}
        for rid, q, code in rows:
            if q == "complaint":
                start, answers = rid, {}
            elif q == "complete":
                start, answers = None, {}
            elif start is not None:
                answers[q] = code
        return start, answers

    def _intake_record(self, question: str, code: str | None) -> flow.Question | None:
        """Store one answer; returns the next question (None: the intake is complete)."""
        self.conn.execute(
            "INSERT INTO clinic.intake_answers (conversation_id, question, answer_code, "
            "chat_message_id) VALUES (%s, %s, %s, %s)",
            (self.conv.id, question, code, self._last_patient_id()),
        )
        _, answers = self._intake_answers()
        return flow.next_question(answers)  # type: ignore[arg-type]

    def _intake_answer(self, question: str, code: str | None, language: str,
                       res: TurnResult) -> None:  # fmt: skip
        nxt = self._intake_record(question, code)
        if nxt is not None:
            self._ask(nxt, language, res)
        else:
            self._intake_close(language, res)

    def _intake_close(self, language: str, res: TurnResult, *, reply: bool = True) -> None:
        """Intake finished (or cut short): a DRAFT triage result for the nurse. Never below the
        escalation floor (also enforced in Postgres at approval, H02-C2); never shown to the
        patient."""
        start, answers = self._intake_answers()
        if start is None:
            return
        sev = [r[0] for r in self.conn.execute(
            "SELECT severity FROM clinic.escalations WHERE conversation_ref = %s",
            (self.conv.ref,)).fetchall()]  # fmt: skip
        level, why = flow.propose({k: v for k, v in answers.items() if v}, sev)
        # E-x (owner 2026-12-22): never below the LIVE floor (open escalations of this
        # conversation or of the same patient on any channel; the H02-C2 rule).
        level, why = flow.raise_to_floor(
            level, why, flow.escalation_floor(self.conn, self.conv.ref, self.conv.patient_id)
        )
        msg_ids = [r[0] for r in self.conn.execute(
            "SELECT chat_message_id FROM clinic.intake_answers WHERE conversation_id = %s "
            "AND id >= %s AND chat_message_id IS NOT NULL ORDER BY id",
            (self.conv.id, start)).fetchall()]  # fmt: skip
        links = [f"{self.conv.ref}:msg:{m}" for m in msg_ids]
        tid = self.conn.execute(
            "INSERT INTO clinic.triage_results (patient_id, intake_ref, urgency, rationale, "
            "origin, model_id, prompt_version, source_links) VALUES "
            "(%s, %s, %s, %s, 'system', 'rules:intake', %s, %s) RETURNING id",
            (self.conv.patient_id, self.conv.ref, level, ";".join(why), flow.PROPOSAL_VERSION,
             Jsonb(links)),
        ).fetchone()[0]  # fmt: skip
        self.conn.execute(
            "INSERT INTO clinic.intake_answers (conversation_id, question, triage_result_id) "
            "VALUES (%s, 'complete', %s)",
            (self.conv.id, tid),
        )
        self.out.audit.write(
            AuditEntry(
                actor_type="service",
                actor_id="intake.triage_proposal",
                action="triage.proposed",
                entity_type="triage_result",
                entity_id=str(tid),
                patient_id=self.conv.patient_id,
                details={
                    "state": "draft",
                    "answers": sorted(k for k, v in answers.items() if v),
                    "rationale": why,
                },  # fmt: skip
                prompt_version=flow.PROPOSAL_VERSION,
                source_links=tuple(links),
            )
        )
        self.alert("triage_review", "review", ("intake.complete",), audience="nurse")
        if reply:
            res.action = "intake_complete"
            self._reply(flow.COMPLETE_TEMPLATE, language, res)

    def _last_assistant(self) -> str | None:
        r = self.conn.execute(
            "SELECT body_text FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'assistant' ORDER BY id DESC LIMIT 1",
            (self.conv.id,),
        ).fetchone()
        return r[0] if r else None

    def _audit_intent(self, o: IntentOutcome) -> None:
        self.out.audit.write(
            AuditEntry(
                actor_type="ai",
                actor_id="chat.intent",
                action="chat.intent",
                entity_type="chat_conversation",
                entity_id=str(self.conv.id),
                patient_id=self.conv.patient_id,
                details={
                    "intent": o.intent,
                    "slot_keys": sorted(o.slots),
                    "call_id": o.call_id,
                    **nlu_audit(o),
                },
                model_id=o.model_id,
                prompt_version=o.prompt_version,
                source_links=(f"{self.conv.ref}:msg:{self._last_patient_id()}",),
            )
        )

    def _last_patient_id(self) -> int:
        r = self.conn.execute(
            "SELECT max(id) FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'patient' AND NOT asr_suspect",
            (self.conv.id,),
        ).fetchone()
        return int(r[0] or 0)

    # -- actions --------------------------------------------------------------------------------
    def _act(self, o: IntentOutcome, language: str, res: TurnResult) -> None:
        i = o.intent or "other"
        res.action = i
        if i == "book_appointment":
            q = dict(o.slots)
            if getattr(self, "_nlu_provider", None):
                q["provider_id"] = self._nlu_provider  # ADR 0040: the doctor named (resolved)
            slots = free_slots(self.conn, q, self.today())
            if slots:
                self._reply("chat.slots_offered", language, res)
                if res.action == i:
                    res.ui = {"kind": "slots", "slots": slots}
                    self._offer("slots", {"slots": slots})
            else:
                self._reply("chat.no_slots", language, res)
                res.ui = {"kind": "booking_link"}
        elif i in NEEDS_IDENTITY:
            if self.verified is None:
                self._verify_prompt(language, res)
            else:
                self._appointments(APPT_INTENT_ACTION.get(i), language, res)
        elif i in FAQ:
            self._reply(FAQ[i], language, res)
        elif i == "request_human":
            self._request_human(language, res)
        elif i == "report_symptoms" and self._intake_answers()[0] is None:
            if flow.mentions_symptom(self._last_patient_text()):
                self._intake_start(language, res)  # a named symptom: the questions at once
            else:
                self._intake_offer(language, res)  # C-c: never started on a remark
        elif i in CLINICAL:
            self.alert("chat_clinical_question", "review", (f"intent.{i}",))
            self.alert("chat_clinical_question", "review", (f"intent.{i}",), audience="nurse")
            self._reply("chat.clinical_question_handoff", language, res)
        elif i == "goodbye":
            self._reply("chat.goodbye", language, res)
        else:
            self._not_understood(language, res)

    def _not_understood(self, language: str, res: TurnResult) -> None:
        """Not an option or request the assistant can act on: the menu (chat; the voice brain
        says a short line instead of the whole menu, U-2)."""
        self._reply("chat.menu", language, res)
        if res.action != "handoff":
            res.ui = {"kind": "menu"}

    def _task_done(self, language: str, res: TurnResult) -> None:
        """A task finished with nothing else open: chat shows the menu again (the voice brain
        says "Anything else?" instead, U-2)."""
        self._reply("chat.menu", language, res)
        if res.action != "handoff":
            res.ui = {"kind": "menu"}

    # -- U-1: choosing which appointment (ADR 0038 §6) -------------------------------------------
    def _upcoming(self) -> list[dict[str, Any]]:
        """The verified patient's upcoming booked appointments, soonest first (system data)."""
        if self.verified is None:
            return []
        return [
            {"appointment_id": str(r[0]), "starts_at": r[1].isoformat(), "provider_name": r[2]}
            for r in self.conn.execute(
                "SELECT a.id, s.starts_at, p.display_name FROM clinic.appointments a "
                "JOIN clinic.slots s ON s.id = a.slot_id JOIN clinic.providers p "
                "ON p.id = s.provider_id WHERE a.patient_id = %s AND a.status = 'booked' "
                "AND s.starts_at > now() ORDER BY s.starts_at, a.id",
                (self.verified,),
            ).fetchall()
        ]

    def _appointments(self, action: str | None, language: str, res: TurnResult,
                      offset: int = 0) -> None:  # fmt: skip
        """`action`: cancel | change | None (not said: the patient chooses after the pick)."""
        appts = self._upcoming()
        res.action = "appointments"
        if not appts:
            res.action = "no_appointment"
            self._reply("chat.no_appointment", language, res)
            if res.action == "no_appointment":
                res.ui = {"kind": "booking_link"}
            return
        if len(appts) == 1:
            # the only one, no list (owner 2026-12-24, ADR 0038 §6): "cancel" / "change" go
            # straight to that action's read-back and confirmation; without an action, the
            # read-back with "1 change, 2 cancel"
            self._appointment_chosen(appts[0]["appointment_id"], action, language, res, only=True)
            return
        pick = self._pick_described(appts) if offset == 0 else None
        if pick is not None:
            # ADR 0040: "cancel the one on the 26th": exactly one own appointment fits what was
            # said -> its read-back (the confirmation stays mandatory)
            self._appointment_chosen(pick, action, language, res)
            return
        offset = offset if 0 <= offset < len(appts) else 0
        page = appts[offset : offset + APPT_PAGE]
        payload = {"ids": [a["appointment_id"] for a in page], "action": action,
                   "offset": offset, "more": offset + APPT_PAGE < len(appts)}  # fmt: skip
        self._present_appointments(page, payload, language, res)

    def _present_appointments(self, page: list[dict], payload: dict, language: str,
                              res: TurnResult) -> None:  # fmt: skip
        """Chat: "Which appointment?" with one button per appointment (and "More")."""
        if not self.send("chat.appointment_choose", language).allowed:
            # not approved yet: the earlier behaviour (the appointments page lists them all)
            self._reply("chat.appointments_listed", language, res)
            res.ui = {"kind": "appointments"} if res.action != "handoff" else None
            return
        res.ui = {"kind": "appointments", "appointments": page, "more": payload["more"]}
        self._offer("appt_list", payload)

    def _appointment_chosen(self, appt_id: str, action: str | None, language: str,
                            res: TurnResult, *, only: bool = False) -> None:  # fmt: skip
        if action == "cancel":
            self._cancel_confirm(appt_id, language, res)
        elif action == "change":
            self._change_confirm(appt_id, language, res)
        else:
            self._appointment_read(appt_id, language, res, only=only)

    def _appt_slots(self, appt_id: str, res: TurnResult, language: str) -> dict | None:
        try:
            return appointment_slots(PgSystemData(self.conn), uuid.UUID(appt_id),
                                     self.verified)  # type: ignore[arg-type]  # fmt: skip
        except (ProvenanceError, ValueError):
            res.action = "handoff"
            self.handoff(language, "chat.appointment_unavailable")
            return None

    def _read_back(self, key: str, kind: str, appt_id: str, language: str, res: TurnResult,
                   action: str) -> None:  # fmt: skip
        """An appointment read back (doctor, day, time from the row) with a 1 / 2 question."""
        minted = self._appt_slots(appt_id, res, language)
        if minted is None:
            return
        res.action = action
        if not self.send(key, language, self._read_back_slots(minted)).allowed:
            self._read_back_refused(appt_id, language, res)  # not approved yet: earlier flow
            return
        card = next((a for a in self._upcoming() if a["appointment_id"] == appt_id), None)
        res.ui = {"kind": "options", "options": ["1", "2"], "appointment": card}
        self._offer(kind, {"appointment_id": appt_id})

    def _read_back_slots(self, minted: dict) -> dict:
        """Chat: the read-back text carries no patient details (the card shows the appointment,
        from the clinic's records); the voice brain speaks them (H12-C3 slots, verified)."""
        return {}

    def _read_back_refused(self, appointment_id: str, language: str, res: TurnResult) -> None:
        """Chat: the earlier behaviour (the appointments page, where each can be changed or
        cancelled)."""
        res.action = "appointments"
        self._reply("chat.appointments_listed", language, res)
        res.ui = {"kind": "appointments"} if res.action != "handoff" else None

    def _cancel_confirm(self, appointment_id: str, language: str, res: TurnResult) -> None:
        self._read_back("chat.cancel_confirm", "cancel_confirm", appointment_id, language, res,
                        "cancel_confirm")  # fmt: skip

    def _change_confirm(self, appointment_id: str, language: str, res: TurnResult) -> None:
        self._read_back("chat.change_confirm", "change_confirm", appointment_id, language, res,
                        "change_confirm")  # fmt: skip

    def _appointment_read(self, appointment_id: str, language: str, res: TurnResult, *,
                          only: bool = False) -> None:  # fmt: skip
        """Chosen, no action said yet: read back, then 1 change / 2 cancel."""
        self._read_back("chat.appointment_chosen", "appointment", appointment_id, language, res,
                        "appointment_read")  # fmt: skip

    def _cancel(self, appointment_id: str, language: str, res: TurnResult) -> None:
        from services.frontdesk.scheduling import Actor, Scheduler, SchedulingError

        try:
            Scheduler(self.conn, outbound=self.out).cancel(
                uuid.UUID(appointment_id),
                actor=Actor("patient_session", f"{self.channel}:{self.conv.id}", self.verified),
            )  # fmt: skip
        except (SchedulingError, ValueError):
            res.action = "handoff"
            self.handoff(language, f"{self.channel}.cancel_failed")
            return
        res.action = "cancelled"
        self._reply("chat.appointment_cancelled", language, res)

    def _change_slots(self, appointment_id: str, language: str, res: TurnResult) -> None:
        """The change is confirmed: free times to move it to (chat: buttons; booking one moves
        the appointment, ADR 0038 §6)."""
        slots = free_slots(self.conn, {}, self.today())
        res.action = "change_slots"
        if not slots:
            self._reply("chat.no_slots", language, res)
            res.ui = {"kind": "booking_link"}
            return
        self._reply("chat.slots_offered", language, res)
        if res.action == "change_slots":
            slots = [{**s, "reschedule_of": appointment_id} for s in slots]
            res.ui = {"kind": "slots", "slots": slots, "reschedule_of": appointment_id}
            self._offer("slots", {"slots": slots, "reschedule_of": appointment_id})

    def _anything_else(self, language: str, res: TurnResult) -> None:
        """After a finished task. Chat: nothing more (the patient types or uses the buttons);
        the voice brain says "Anything else?" (U-2)."""

    def _do_appointment_choice(self, c: tuple[str, Any], language: str, res: TurnResult) -> bool:
        """U-1 constrained replies, both channels. Returns False if `c` is not one of them."""
        kind, value = c
        if kind in ("appt_pick", "appt_next", "cancel_yes", "change_yes", "change_no",
                    "appt_cancel", "appt_change") and self.verified is None:  # fmt: skip
            self._need_verified(language, res)  # never act unverified
            return True
        if kind == "appt_pick":
            self._appointment_chosen(value["appointment_id"], value.get("action"), language, res)
        elif kind == "appt_next":
            self._appointments(value.get("action"), language, res,
                               int(value.get("offset") or 0) + APPT_PAGE)  # fmt: skip
        elif kind == "cancel_yes":
            self._cancel(value, language, res)
        elif kind == "cancel_no":
            res.action = "kept"
            self._task_done(language, res)
        elif kind == "change_yes":
            self._change_slots(value, language, res)
        elif kind == "change_no":
            if len(self._upcoming()) > 1:
                self._appointments("change", language, res)
            else:
                res.action = "kept"
                self._task_done(language, res)
        elif kind == "appt_cancel":
            self._cancel_confirm(value, language, res)
        elif kind == "appt_change":
            self._change_slots(value, language, res)  # already read back (appointment offer)
        else:
            return False
        return True

    def _need_verified(self, language: str, res: TurnResult) -> None:
        self._verify_prompt(language, res)

    # -- C-c: the intake is offered, never started on an admin remark (ADR 0038 §3) -------------
    def _last_patient_text(self) -> str | None:
        r = self.conn.execute(
            "SELECT body_text FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'patient' AND NOT asr_suspect ORDER BY id DESC LIMIT 1",
            (self.conv.id,),
        ).fetchone()
        return r[0] if r else None

    def _intake_offer(self, language: str, res: TurnResult) -> None:
        res.action = "intake_offer"
        complaint = self._last_patient_id()
        if not self.send(INTAKE_OFFER, language).allowed:
            # Not approved yet (or blocked): the clinic team gets the message; never a
            # questionnaire on a remark that may not be a complaint, never silence.
            res.action = "report_symptoms"
            codes = ("intent.report_symptoms", "intake.offer_unavailable")
            self.alert("chat_clinical_question", "review", codes)
            self.alert("chat_clinical_question", "review", codes, audience="nurse")
            self._reply("chat.clinical_question_handoff", language, res)
            return
        res.ui = {"kind": "options", "options": ["1", "2"]}
        self._offer("intake_offer", {"complaint_message_id": complaint})

    # -- C-a / C-b: identity (ADR 0038 §1-2) ----------------------------------------------------
    def _verify_prompts_in_row(self) -> int:
        """How many of the latest assistant messages, in a row, asked for identity."""
        keys = {self.template_for(k) for k in VERIFY_KEYS} | set(VERIFY_KEYS)
        n = 0
        for (key,) in self.conn.execute(
            "SELECT template_key FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'assistant' ORDER BY id DESC LIMIT %s",
            (self.conv.id, VERIFY_PROMPT_CAP + 1),
        ).fetchall():
            if key not in keys:
                break
            n += 1
        return n

    def _verify_prompt(self, language: str, res: TurnResult, key: str = "chat.verify_needed",
                       ui: dict[str, Any] | None = None) -> None:  # fmt: skip
        """C-b: the identity prompt, at most VERIFY_PROMPT_CAP times in a row; after that a
        person is offered (front-desk alert + safety.handoff_offer), never the same prompt
        again."""
        if self._verify_prompts_in_row() >= VERIFY_PROMPT_CAP:
            res.action = "handoff"
            res.ui = None
            self.handoff(language, "chat.verify_repeat")
            return
        action = res.action
        self._reply(key, language, res)
        if res.action == action:
            res.ui = ui or {"kind": "verify"}
            self._offer("verify", {})

    def _identity_typed(self, text: str, ident: typed_identity.TypedIdentity, pt: PatientText,
                        ctx: TurnContext, esc: EscalationService, language: str,
                        res: TurnResult) -> None:  # fmt: skip
        """C-a: identity details typed into the chat. The rules run on what was typed (code);
        the classifier and guard B see the message with the details replaced by placeholders
        (every message is still checked, ADR 0031; identifiers never reach a model). Safety
        first, exactly as for any message; then the verification starts in code."""
        before = ctx.latch.route
        rules_out = esc.process_turn(pt, ctx)
        red = PatientText(ident.redacted)
        m = self.models
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(m.inbound.check, ident.redacted) if m.inbound else None
            e_out = esc.process_turn_union(
                red, ctx, m.classifier or _DownClassifier(), model_text_only=True,
                model_input="redacted",
            )  # fmt: skip
            v = f.result() if f else _down_verdict()
        inbound = InboundSafetyService(_Fixed(v), self.out.sender, self.out.alerts,
                                       self.out.audit, esc)  # fmt: skip
        in_out = inbound.handle(red, ctx, health_reasons=e_out.health_reasons, reply=False)
        self._record_guard_flag(v, in_out, bool(e_out.health_reasons))
        self._record_checks(e_out, v, "redacted", rules_route=rules_out.result_route)
        res.route = ctx.latch.route.name.lower()
        if self._after_escalation(ctx, language, res):
            return
        if ctx.latch.route == Route.URGENT_REVIEW and before < Route.URGENT_REVIEW:
            self._urgent_offer(language, res)
            return
        if v.label == "error":
            res.action = "handoff"  # guard B down: fail closed, as for every message
            self.handoff(language, "inbound.error")
            return
        res.action = "verify_identity"
        if self.verified is not None:
            self._task_done(language, res)  # already verified on this chat
            return
        if not ident.complete:
            self._verify_prompt(language, res)
            return
        self._start_verification(ident, language, res)

    def _start_verification(self, ident: typed_identity.TypedIdentity, language: str,
                            res: TurnResult) -> None:  # fmt: skip
        """Identifier + date of birth typed in the chat -> the same verifier as the form (one-
        time code by SMS to the REGISTERED phone, the same answer whether or not the details
        matched, 3 failures lock, every attempt audited without identifiers). The page shows
        the code entry of the verification form for this verification."""
        from services.frontdesk import identity_web

        if self._verify_prompts_in_row() >= VERIFY_PROMPT_CAP:
            self._verify_prompt(language, res)  # C-b: a person instead
            return
        vid = identity_web.new_verification_id()
        status = identity_web.start(
            self.conn, vid, dob=ident.dob.isoformat() if ident.dob else "",
            mrn=ident.mrn, phone=ident.phone, language=language,
        )  # fmt: skip
        if status == "locked":
            res.action = "identity_locked"
            from services.safety.provenance import config_slot

            if not self.send("identity.locked", language,
                             {"clinic_phone": config_slot(self.out.config, "clinic_phone")}
                             ).allowed:  # fmt: skip
                self.handoff(language, "chat.identity_locked")
            return
        ui = {"kind": "verify", "verification_id": vid}
        if self.send(VERIFY_CODE_SENT, language).allowed:
            res.ui = ui
            self._offer("verify", {})
            return
        self._verify_prompt(language, res, ui=ui)  # not approved yet: the approved prompt

    # -- C-f: which checks ran on this message (ADR 0038 §5) -------------------------------------
    def _record_checks(  # noqa: ANN401 - e_out: an EscalationOutcome (or one with no classifier)
        self, e_out: Any, verdict: InboundVerdict | None, model_input: str, *,
        rules_route: Route | None = None, skipped: str | None = None,
    ) -> None:  # fmt: skip
        """One row per check for the staff "checks ran" line: the rules, the classifier (what
        it was shown and what it answered) and guard B. Codes only. Never stops the turn."""
        mid = self._last_patient_id()
        if not mid:
            return
        c = getattr(e_out, "classifier", None) or {}
        rows: list[tuple] = []
        rr = rules_route if rules_route is not None else (
            Route[c["rules_route"].upper()] if c.get("rules_route") else None)  # fmt: skip
        if rr is not None:
            rows.append(("rules", "none", rr.name.lower(), None, None, None, None))
        if skipped:
            rows.append(("models_skipped", "none", skipped, None, None, None, None))
        if c:
            rows.append(("classifier", model_input, c.get("route") or c.get("status") or "error",
                         c.get("status"), c.get("category"), c.get("model_id"),
                         c.get("prompt_version")))  # fmt: skip
        if verdict is not None:
            rows.append(("guard_b", model_input, verdict.label, verdict.reason, None,
                         verdict.model_id, verdict.prompt_version))  # fmt: skip
        try:
            with self.conn.transaction():
                for kind, inp, outcome, status, cat, model, pv in rows:
                    self.conn.execute(
                        "INSERT INTO clinic.chat_message_checks (conversation_id, "
                        "chat_message_id, check_kind, model_input, outcome, status, category, "
                        "model_id, prompt_version) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                        (self.conv.id, mid, kind, inp, outcome, status, cat, model, pv),
                    )
        except Exception:  # noqa: BLE001 - a staff view; the safety outcome already stands
            log_event("chat.checks_record_failed", reason_code="chat.checks")

    def _match(self, text: str, offer: tuple[str, dict] | None) -> tuple[str, Any] | None:
        """Decision B matcher (the voice brain adds its spoken offers)."""
        return _match_constrained(text, offer)

    def _reply(self, key: str, language: str, res: TurnResult) -> None:
        if not self.send(key, language).allowed:
            res.action = "handoff"
            res.ui = None
            self.handoff(language, f"chat.blocked.{key}")

    def _request_human(self, language: str, res: TurnResult,
                       ctx: TurnContext | None = None) -> None:  # fmt: skip
        """C-7: always acknowledged ("connecting you to a member of staff") and queued for
        staff; with an emergency open the queue alert keeps the emergency severity."""
        res.action = "request_human"
        sev = "emergency" if ctx is not None and ctx.latch.route >= Route.EMERGENCY else "review"
        self.alert("chat_human_requested", sev, ("chat.human_requested",))
        self._reply("chat.transfer_requested", language, res)


# Owner item 8 (ADR 0030 §6) and ADR 0031: a constrained reply (button, typed option, spoken or
# keypad) is shown to the classifier and guard B as the text of the option chosen, never as the
# bare digit. Identifiers and codes are never sent to a model (None).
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
    "intake_offer:yes": "Yes, I would like to answer the nurse's questions about my symptoms.",
    "intake_offer:no": "No, I do not want to answer questions about symptoms now.",
    # calls (ADR 0032): keypad menu keys and the booking / cancelling confirmations
    "slots_next": "Please tell me more free appointment times.",
    "confirm_yes": "Yes, please book that appointment time.",
    "confirm_no": "No, I would like a different appointment time.",
    "cancel_yes": "Yes, please cancel my appointment.",
    "appt_pick": "I choose this appointment from the list you read out.",
    "appt_next": "Please tell me my other appointments.",
    "change_yes": "Yes, please change this appointment to another time.",
    "change_no": "No, I do not want to change this appointment.",
    "cancel_no": "No, please keep my appointment.",
    "menu:book": "I would like to book an appointment.",
    "menu:appointments": "I would like to hear or change my appointment.",
    "menu:language": "Please speak in the other language.",
    "menu:other": "I pressed a key that is not one of the options.",
    "menu:repeat": "Please repeat the options.",
    # ADR 0041: "Did you say Friday?"
    "heard_yes": "Yes, that is what I said.",
    "heard_no": "No, that is not what I said.",
    # ADR 0040: "Did you mean Dr X?"
    "clarify_doctor:yes": "Yes, that is the doctor I meant.",
    "clarify_doctor:no": "No, that is not the doctor I meant.",
}


def intake_context_text(complaint: str | None, answers: dict[str, str | None], question: str,
                        code: str) -> str:  # fmt: skip
    """C-e (owner decision 2026-12-24, ADR 0038 §4): the classifier's view of one intake answer:
    the complaint, the questions answered before it, and this question with this answer, as one
    message. Pure; used by the engine and by the train/dev check (eval.shared.intake_context)."""
    lines = [
        "The patient is answering the clinic's own intake questions about their complaint.",
        f"Patient's complaint: {complaint or '(not recorded)'}",
    ]
    for q in flow.QUESTIONS:
        if q.key == question:
            break
        if answers.get(q.key):
            ans = OPTION_TEXT.get(f"intake:{q.key}:{answers[q.key]}", answers[q.key])
            lines.append(f"Question: {flow.QUESTION_TEXT[q.key]} Answer: {ans}")
    opt = OPTION_TEXT.get(f"intake:{question}:{code}", f"{question} {code}")
    lines.append(f"Question: {flow.QUESTION_TEXT[question]} Answer: {opt}")
    return "\n".join(lines)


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
    if kind == "intake_offer":
        return OPTION_TEXT[f"intake_offer:{value[0]}"]
    if kind == "menu":
        return OPTION_TEXT.get(f"menu:{value}", OPTION_TEXT["menu:other"])
    if kind == "clarify_doctor":
        return OPTION_TEXT[f"clarify_doctor:{value[0]}"]
    return OPTION_TEXT.get(kind)


def nlu_audit(o: IntentOutcome) -> dict[str, Any]:
    """ADR 0040, rule 4: what the understanding call returned, as codes (no words, no ids)."""
    from services.chat.nlu import NluOutcome  # noqa: PLC0415

    if not isinstance(o, NluOutcome):
        return {}
    return {"nlu": {"confidence": o.confidence, "option": o.option_ref is not None,
                    "doctor": o.doctor_id is not None, "date_kind": o.date_expr.kind,
                    "part_of_day": o.part_of_day}}  # fmt: skip


def _staff_word(text: str) -> bool:
    return text.strip().lower().strip(".!") in STAFF_WORDS


def _match_constrained(text: str, offer: tuple[str, dict] | None) -> tuple[str, Any] | None:
    """Decision B: the option the WHOLE message exactly matches, or None (-> full pipeline)."""
    if offer is None:
        return None
    kind, payload = offer
    if kind == "slots":
        slots = payload.get("slots") or []
        n = flow.match_number(text, len(slots)) or flow.match_choice(text, len(slots))
        return ("slot", slots[n - 1]) if n else None
    if kind == "verify":
        return ("otp", None) if flow.match_otp(text) else None
    if kind == "intake":
        q = {x.key: x for x in flow.QUESTIONS}.get(payload.get("question"))
        code = flow.match_question(text, q) if q else None
        return ("intake", (q.key, code)) if code else None
    if kind == "intake_offer":
        code = flow.match_question(text, flow.INTAKE_OFFER)
        return ("intake_offer", (code, payload.get("complaint_message_id"))) if code else None
    if kind == "clarify_doctor":  # ADR 0040
        yn = clarify_doctor_answer(text)
        return ("clarify_doctor", (yn, payload)) if yn else None
    return match_appointment_offer(text, offer, flow.match_number, flow.match_choice)


def match_appointment_offer(text: str, offer: tuple[str, dict] | None, number: Callable,
                            choice: Callable) -> tuple[str, Any] | None:  # fmt: skip
    """U-1 (ADR 0038 §6): replies to the appointment questions. `number` / `choice`: the
    channel's closed option grammar (chat: flow; calls add spoken number words)."""
    from services.voice import choices  # pure (flow only); no voice I/O

    if offer is None:
        return None
    kind, payload = offer
    t = (flow.normalise_reply(text) or "").strip()
    if kind == "appt_list":
        ids = payload.get("ids") or []
        if t in NEXT_REPLIES and payload.get("more"):
            return ("appt_next", payload)
        n = number(text, len(ids)) or choice(text, len(ids))
        if n:
            return ("appt_pick", {"appointment_id": ids[n - 1], "action": payload.get("action")})
        return None
    if kind in ("cancel_confirm", "change_confirm"):
        yn = flow.match_question(text, flow.INTAKE_OFFER) or choices.yes_no(text)
        if yn is None:
            return None
        return (f"{kind.split('_')[0]}_{yn}", payload["appointment_id"])
    if kind == "appointment":
        act = choices.appointment_action(text)
        return (f"appt_{act}", payload["appointment_id"]) if act else None
    return None


def free_slots(
    conn: psycopg.Connection, slots: dict[str, str], today: dt.date, limit: int = 6
) -> list[dict[str, Any]]:
    """Open future slots (system data) filtered by the intent's closed values."""
    spec = slots.get("specialty")
    spec = SPECIALTY_DB.get(spec, spec) if spec else None
    if slots.get("date"):
        day = dt.date.fromisoformat(slots["date"])
        start, end = local_day_bounds(day)
        if slots.get("week"):  # ADR 0040: "next week" = the 7 days from that Monday
            _, end = local_day_bounds(day + dt.timedelta(days=6))
    else:
        start, _ = local_day_bounds(today)
        _, end = local_day_bounds(today + dt.timedelta(days=14))
    rows = conn.execute(
        "SELECT s.id, p.display_name, s.starts_at, s.ends_at FROM clinic.slots s "
        "JOIN clinic.providers p ON p.id = s.provider_id WHERE s.status = 'open' AND p.active "
        "AND s.starts_at > now() AND s.starts_at >= %(a)s AND s.starts_at < %(b)s "
        "AND (%(sp)s::text IS NULL OR p.specialty = %(sp)s) "
        "AND (%(pv)s::uuid IS NULL OR p.id = %(pv)s::uuid) ORDER BY s.starts_at LIMIT %(n)s",
        {"a": start, "b": end, "sp": spec, "n": limit, "pv": slots.get("provider_id")},
    ).fetchall()
    return [
        {
            "slot_id": str(r[0]),
            "provider_name": r[1],
            "starts_at": r[2].isoformat(),
            "ends_at": r[3].isoformat(),
        }  # fmt: skip
        for r in rows
    ]


def messages(
    conn: psycopg.Connection, conversation_id: uuid.UUID, after_id: int = 0, *, staff: bool = False
) -> list:
    """`staff=True` (front-desk view only) adds the drug-name correction of patient lines
    (ADR 0029 §6). The patient's own view NEVER gets it (rule 1: staff-facing only)."""
    rows = conn.execute(
        "SELECT m.id, m.role, m.body_text, m.template_key, m.created_at, u.display_name, "
        "m.drug_names, m.asr_suspect, m.input_method FROM clinic.chat_messages m "
        "LEFT JOIN clinic.users u ON u.id = m.author_id "
        "WHERE m.conversation_id = %s AND m.id > %s ORDER BY m.id",
        (conversation_id, after_id),
    ).fetchall()
    checks: dict[int, list[dict[str, Any]]] = {}
    if staff:
        # C-f (ADR 0038 §5): which safety checks ran on each patient line (codes only)
        for mid, kind, inp, outcome, st, cat, pv in conn.execute(
            "SELECT chat_message_id, check_kind, model_input, outcome, status, category, "
            "prompt_version FROM clinic.chat_message_checks WHERE conversation_id = %s "
            "AND chat_message_id > %s ORDER BY id",
            (conversation_id, after_id),
        ).fetchall():
            checks.setdefault(mid, []).append({"kind": kind, "input": inp, "outcome": outcome,
                                               "status": st, "category": cat,
                                               "prompt_version": pv})  # fmt: skip
    out = []
    for r in rows:
        m = {
            "id": r[0],
            "role": r[1],
            "text": r[2],
            "template_key": r[3],
            "created_at": r[4].isoformat(),
            "author": r[5],
        }
        if staff and r[1] == "patient" and r[6] is not None:
            m["drug_names"] = _staff_drug_names(r[6])
        if r[7]:
            # "[unclear audio]" (ADR 0030 §4): staff see a greyed label, never the patient view
            if not staff:
                continue
            m["unclear"] = True
        if r[8] is not None:
            m["input"] = r[8]  # "typed" / "key" on the call instead of spoken (ADR 0036)
        if staff and r[1] == "patient":
            m["checks"] = checks.get(r[0], [])
        out.append(m)
    return out


def _staff_drug_names(dn: dict) -> dict:
    if dn.get("unavailable"):
        return {"unavailable": True}
    ms = dn.get("mentions", [])
    return {
        "marked_text": dn.get("marked_text"),
        "corrections": [
            {"heard": m["original"], "name": m["name"], "source": m["source"]}
            for m in ms
            if m["action"] == "corrected"
        ],
        "flags": [
            {"heard": m["original"], "suggestion": m["name"], "source": m["source"]}
            for m in ms
            if m["action"] == "flagged"
        ],
    }
