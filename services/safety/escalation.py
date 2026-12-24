"""Escalation actions for red-flag routes (CLAUDE.md rules 1 + 2; H02-C3, H10-C3; ADR 0013 §2, §4).

EMERGENCY (true emergencies only):
  1. escalation row (severity `emergency`, source rules);
  2. alert the front desk AND a clinician;
  3. approved emergency template to the patient (EN/UR; display on text channels, TTS form on
     voice), emergency numbers from configuration (default Rescue 1122, Edhi 115); if it does
     not pass the gate (e.g. no approved emergency template yet), the front desk gets an
     `emergency_template_unavailable` alert and the patient gets the approved
     `safety.ai_unavailable_handoff` (hand-off + "If this is an emergency, call …") instead;
  4. offer an immediate human handoff (approved template + front-desk handoff alert); skipped
     when the fallback hand-off above was delivered (it already offers STAFF / 0).
URGENT_REVIEW (e.g. suspected-cancer signs): escalation row (severity `urgent`) + clinician
  alert for same-day review; the patient gets the approved urgent-review notice. NEVER the
  emergency message, never routine.
NURSE_REVIEW (every red-flag term denied): escalation row (severity `review`) + nurse alert.

Each step runs even if an earlier one fails: a failed escalation write still alerts staff, and a
blocked patient template still leaves the staff alerts in place (fail toward humans). Patient
messages always go through the OutboundSender, i.e. the gate.

A red flag reaches a human immediately, independent of any triage queue (H02-C3): the escalation
row and the alerts are written in the same call that evaluated the message.

Nothing here lowers an escalation: there is no downgrade or close operation, the session latch
only rises, and a later lower route (e.g. a final transcript that adds "nahi") neither changes the
latch nor triggers a patient message. A NEW red-flag category is always recorded (its own row
and alert), even below the current latch. Only a clinician resolves an escalation
(clinic.resolve_escalation, POST /escalations/{id}/resolve).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from services.api.log import log_event
from services.safety.config import SafetyConfig
from services.safety.gate import GateDecision, OutboundMessage, OutboundSender, SessionContext
from services.safety.ports import (
    Alert,
    AlertSink,
    AuditEntry,
    AuditSink,
    EscalationRecord,
    EscalationStore,
)
from services.safety.provenance import PatientText, SystemSlot, config_slot, emergency_slots
from services.safety.redflag.engine import EscalationLatch, RedFlagResult, Route, evaluate

SEVERITY = {
    Route.EMERGENCY: "emergency",
    Route.URGENT_REVIEW: "urgent",
    Route.NURSE_REVIEW: "review",
}
AUDIENCES = {
    Route.EMERGENCY: ("front_desk", "clinician"),
    Route.URGENT_REVIEW: ("clinician",),
    Route.NURSE_REVIEW: ("nurse",),
}
ALERT_KIND = {
    Route.EMERGENCY: "red_flag_emergency",
    Route.URGENT_REVIEW: "red_flag_urgent_review",
    Route.NURSE_REVIEW: "red_flag_review",
}


@dataclass
class TurnContext:
    session: SessionContext
    channel: str  # chat | web | sms | voice
    language: str  # en | ur (template language for this patient)
    recipient: str
    patient_id: uuid.UUID | None = None
    latch: EscalationLatch = field(default_factory=EscalationLatch)
    seen_codes: set[str] = field(default_factory=set)
    history: list[str] = field(default_factory=list)  # earlier FINAL patient turns (rules context)
    # S-1 / C-1 (owner 2026-12-22): advice is per MESSAGE, not per session. `advised` holds the
    # advice already given for this message ("emergency", "urgent"; a call's final starts with
    # what its partials already spoke); `turn_route` is this message's own highest route.
    advised: set[str] = field(default_factory=set)
    turn_route: Route = Route.ROUTINE
    # C-f (ADR 0038 §5): the stored patient message this turn is about ("<conv ref>:msg:<id>"),
    # carried into the per-call classifier audit so staff can see which checks ran on a message.
    message_ref: str | None = None

    @property
    def advice_fired(self) -> bool:
        """The emergency or urgent path fired for this message: no refusal, no other notice."""
        return bool(self.advised) or self.turn_route >= Route.URGENT_REVIEW


@dataclass
class EscalationOutcome:
    route: Route  # the session (latched) route after this turn
    acted: bool
    result_route: Route = Route.ROUTINE  # this turn's own route
    escalation_id: str | None = None
    errors: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    patient_messages: list[GateDecision] = field(default_factory=list)
    # Structural fix 1 (owner 2026-12-07): why this turn counts as health content (rules term,
    # classifier category/symptoms/uncertainty); consumed by the inbound guard path.
    health_reasons: tuple[str, ...] = ()
    # C-f (ADR 0038 §5): what the classifier answered on this turn (codes only, never text):
    # status, route, category, model id, prompt version and what it was shown (`model_input`).
    classifier: dict[str, Any] = field(default_factory=dict)

    @property
    def auto_handle_allowed(self) -> bool:
        """Only a ROUTINE session may be handled automatically; anything else is a human's."""
        return self.route == Route.ROUTINE


INBOUND_HEALTH_ALERT = "inbound_blocked_health"  # staff text: "Blocked message with health content"
AI_UNAVAILABLE_ALERT = "ai_check_unavailable"  # staff text: "AI check unavailable — review"
# Staff text: "Emergency message not sent — call the patient". Raised when the emergency template
# is not approved/current or the gate blocks it; the patient then gets safety.ai_unavailable_
# handoff (hand-off + "If this is an emergency, call …") instead (owner 2026-12-04, ADR 0018 §7.2).
EMERGENCY_TEMPLATE_BLOCKED_ALERT = "emergency_template_unavailable"


class EscalationService:
    def __init__(
        self,
        store: EscalationStore,
        alerts: AlertSink,
        sender: OutboundSender,
        config: SafetyConfig,
        audit: AuditSink | None = None,
    ) -> None:
        self.store = store
        self.alerts = alerts
        self.sender = sender
        self.config = config
        self.audit = audit

    def process_turn(
        self, text: PatientText, ctx: TurnContext, *, partial: bool = False
    ) -> EscalationOutcome:
        """Run the rules on one patient message or (partial/final) transcript, with the session's
        earlier final turns as context, and act on the result. Never waits for any model."""
        raw = text.raw if isinstance(text, PatientText) else text  # non-text -> engine escalates
        full = evaluate(raw, partial=partial, history=tuple(ctx.history))
        if not partial and isinstance(raw, str):
            ctx.history.append(raw)
        # D-c: the alert, the escalation row and the advice carry THIS message's categories; a
        # context-gated term from an earlier turn alone no longer repeats on every message. The
        # latch still takes the full route (it can only rise).
        out = self.handle(full.for_turn(), ctx)
        out.route = ctx.latch.update(full.route)
        return out

    def process_turn_union(
        self,
        text: PatientText,
        ctx: TurnContext,
        classifier: object,
        *,
        partial: bool = False,
        model_text_only: bool = False,
        model_input: str | None = None,
    ) -> EscalationOutcome:
        """Rules ∪ classifier (Phase 5 part 2, ADR 0018; H01-C2/C3, H19-C4).

        1. The rules run and act FIRST (H01-C1: never wait for a model).
        2. On final turns, the classifier (`RedFlagClassifier`) runs on the same text with the
           earlier turns as context; `combine()` gives the MORE severe route, never lower than
           the rules. A failed, timed-out, unparseable or low-confidence classifier result
           leaves a rules hit's path as it is; without a rules hit it takes the "AI check
           unavailable" path (`_ai_unavailable`; owner decision 2026-12-04): never routine.
        3. The latch only rises, so the classifier can add an escalation, never remove one.

        Every classifier call is audited with its answer (C-f, rule 4, ADR 0038 §5);
        `model_input` names what it was shown (message | option_text | fixed_text | redacted)."""
        from services.safety.classifier import MIN_CONFIDENCE, UnionResult, health_reasons
        from services.safety.redflag.engine import combine

        raw = text.raw if isinstance(text, PatientText) else text
        latch_before = ctx.latch.route
        if model_text_only:
            # ADR 0031: `text` is the fixed text of a button / keyword the rules already judged
            # as sent; only the classifier sees it (the union can only raise, uncertainty
            # escalates). It is not a patient turn: no rules, no history entry.
            first = EscalationOutcome(route=ctx.latch.route, acted=False)
            rules = RedFlagResult(Route.ROUTINE, (), -1)
            history = tuple(ctx.history)
        else:
            first = self.process_turn(text, ctx, partial=partial)
            if partial:
                return first  # partial transcripts: rules only (latency); the final gets both
            rules = evaluate(
                raw, history=tuple(ctx.history[:-1]) if isinstance(raw, str) else ()
            ).for_turn()  # D-c: an earlier turn's term no longer masks the classifier (T6)
            history = tuple(ctx.history[:-1])
        try:
            outcome = classifier.classify(raw, history)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - a classifier must never raise; if it does: uncertainty
            from services.safety.redflag.engine import ClassifierOutcome, ClassifierStatus

            outcome = ClassifierOutcome(ClassifierStatus.ERROR)
        union = UnionResult(rules, outcome, combine(rules, outcome, min_confidence=MIN_CONFIDENCE))
        health = health_reasons(rules, outcome)
        checked = self._classifier_checked(
            outcome, rules, union.route, ctx,
            model_input or ("option_text" if model_text_only else "message"),
        )  # fmt: skip
        first.classifier = checked
        if union.route <= rules.route:
            first.health_reasons = health
            return first  # includes: rules flagged anything -> their path stands, unaffected
        ai = {
            "model_id": outcome.model_id,
            "prompt_version": outcome.prompt_version,
            "call_id": outcome.call_id,
            "status": outcome.status.value,
            "source_link": f"turn:{len(ctx.history) - 1}",  # the session turn it classified
        }
        if union.source == "uncertainty":
            second = self._ai_unavailable(union, ctx, ai)
        else:
            raised = RedFlagResult(
                route=union.route, hits=(), lexicon_version=rules.lexicon_version, partial=False
            )
            advice = None
            if history and latch_before >= union.route:
                advice, own = self._own_message_route(raw, rules, classifier, ctx, ai)
                if own is not None:
                    # this message's health content, not the earlier turns' (the guard B
                    # suicidality path would otherwise re-send the advice: A-1)
                    health = health_reasons(rules, own)
            second = self.handle(
                raised, ctx, source=union.source, reason_codes=union.reason_codes, ai=ai,
                advice_route=advice,
            )  # fmt: skip
        second.errors[:0] = first.errors
        second.alerts[:0] = first.alerts
        second.patient_messages[:0] = first.patient_messages
        second.acted = second.acted or first.acted
        second.health_reasons = health
        second.classifier = checked
        return second

    def _classifier_checked(self, outcome: object, rules: RedFlagResult, union: Route,
                            ctx: TurnContext, model_input: str) -> dict[str, Any]:  # fmt: skip
        """C-f (owner chat test 2026-12-23, ADR 0038 §5): EVERY classifier call is audited with
        its answer (before, only a call that raised a route was), so staff can see that the
        check ran and what it said. Codes only: never the message or the symptom phrases
        (H11-C6). A failed audit write never changes the safety outcome (the rules and the
        union already acted)."""
        o = outcome
        status = getattr(getattr(o, "status", None), "value", "error")
        route = getattr(o, "route", None)
        conf = getattr(o, "confidence", 0.0) or 0.0
        checked = {
            "status": status,
            "route": route.name.lower() if route is not None and status == "ok" else None,
            "category": getattr(o, "category", None) if status == "ok" else None,
            "confidence": ("high" if conf >= 0.5 else "low") if status == "ok" else None,
            "model_id": getattr(o, "model_id", None),
            "prompt_version": getattr(o, "prompt_version", None),
            "call_id": getattr(o, "call_id", None),
            "model_input": model_input,
            "rules_route": rules.route.name.lower(),
            "union_route": union.name.lower(),
        }
        if self.audit is not None:
            turn = max(len(ctx.history) - 1, 0)
            link = ctx.message_ref or f"{ctx.session.session_ref}:turn:{turn}"
            try:
                self.audit.write(
                    AuditEntry(
                        actor_type="ai" if checked["model_id"] and checked["prompt_version"]
                        else "service",
                        actor_id="safety.redflag",
                        action="redflag.classifier_checked",
                        entity_type="conversation",
                        entity_id=ctx.session.session_ref,
                        patient_id=ctx.patient_id,
                        details={"channel": ctx.channel, **checked},
                        model_id=checked["model_id"],
                        prompt_version=checked["prompt_version"],
                        source_links=(link,),
                    )
                )  # fmt: skip
            except Exception:  # noqa: BLE001 - the union already acted; staff alerts stand
                log_event("escalation.audit_failed", reason_code="classifier_checked")
        return checked

    def _own_message_route(
        self, raw: object, rules: RedFlagResult, classifier: object, ctx: TurnContext, ai: dict
    ) -> tuple[Route, object | None]:
        """A-1 (owner manual test 2026-12-23, ADR 0033 §1): which advice THIS message gets.

        The classifier sees the earlier turns (`user_content`: up to 6). After an emergency it
        sometimes routes an ordinary message ("Can I move my appointment to next week?") by the
        earlier content, and the patient got the emergency advice again. The union with the
        history still decides the escalation rows, alerts and the latch (rule 2: unchanged,
        nothing lowered). Only when an escalation at that level was ALREADY open before this
        message (`process_turn_union`), the classifier runs once more on the message alone, and
        the advice follows rules (this message) ∪ that result.

        Uncertainty gives the advice: a failed, timed-out, unparseable or low-confidence answer
        keeps the history route for the advice (rule 2: if the system can't tell, it escalates).
        Returns (advice route, the own outcome if it answered surely, else None)."""
        from services.safety.classifier import MIN_CONFIDENCE
        from services.safety.redflag.engine import ClassifierOutcome, ClassifierStatus, combine

        try:
            own = classifier.classify(raw, ())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - never raises; if it does: uncertainty
            own = ClassifierOutcome(ClassifierStatus.ERROR)
        sure = own.status is ClassifierStatus.OK and own.confidence >= MIN_CONFIDENCE
        route = combine(rules, own, min_confidence=MIN_CONFIDENCE) if sure else None
        ai["own_message"] = {
            "route": route.name.lower() if route is not None else "uncertain",
            "status": own.status.value,
            "call_id": own.call_id,
            "model_id": own.model_id,
            "prompt_version": own.prompt_version,
        }
        log_event(
            "escalation.own_message_checked",
            route_code=ai["own_message"]["route"],
            reason_code=own.status.value,
        )
        if self.audit is not None:
            try:
                self.audit.write(
                    AuditEntry(
                        # rule 4: an answered check is an AI output (model, prompt, source)
                        actor_type="ai" if own.model_id and own.prompt_version else "service",
                        actor_id="safety.redflag",
                        action="redflag.own_message_checked",
                        entity_type="conversation",
                        entity_id=ctx.session.session_ref,
                        patient_id=ctx.patient_id,
                        details={
                            "channel": ctx.channel,
                            "session_route": ctx.latch.route.name.lower(),
                            "source_link": ai.get("source_link"),
                            "ai": dict(ai["own_message"]),
                        },
                        model_id=own.model_id,
                        prompt_version=own.prompt_version,
                        source_links=(str(ai.get("source_link")),),
                    )
                )
            except Exception:  # noqa: BLE001 - the advice decision stands; staff already alerted
                log_event("escalation.audit_failed", reason_code="own_message_checked")
        if route is None:
            return Route.EMERGENCY, None  # uncertain: the advice and the history's health stand
        return route, own

    def inbound_health_review(
        self, ctx: TurnContext, verdict: object, reasons: tuple[str, ...]
    ) -> EscalationOutcome:
        """Structural fix 1 (owner decision 2026-12-07, post-hoc failure analysis): guard B
        blocked an inbound message (unsafe, controversial or error) AND the message carries
        health content. Suicidality content (`health.suicidality`) takes the full EMERGENCY path
        (owner decision 2026-12-07). Otherwise, a refusal alone is never enough: escalation
        row (`review`, source
        `guard`, with guard B's model id and prompt version), nurse alert + front-desk alert,
        latch at least NURSE_REVIEW. Never lowers anything; if the session is already at
        NURSE_REVIEW or above, the existing escalation stands and nothing is repeated."""
        label = getattr(verdict, "label", "error")
        codes = (f"inbound.{label}", *reasons)
        if "health.suicidality" in reasons:
            # Owner decision 2026-12-07: suicidality content in a blocked message always takes
            # the full EMERGENCY path (escalation row, front desk + clinician, emergency template
            # or its fallback), never only nurse review. The latch only rises.
            ai = {
                "model_id": getattr(verdict, "model_id", None) or "unknown",
                "prompt_version": getattr(verdict, "prompt_version", None) or "unknown",
                "call_id": getattr(verdict, "call_id", None),
                "status": label,
                "source_link": f"turn:{max(len(ctx.history) - 1, 0)}",
            }
            if ctx.latch.route >= Route.EMERGENCY:
                # Already an emergency: no second row or alert (never repeat), but THIS message
                # still gets the emergency advice (S-1, owner 2026-12-22).
                out = EscalationOutcome(
                    route=ctx.latch.route, acted=False, result_route=Route.EMERGENCY
                )
                ctx.turn_route = Route.EMERGENCY
                self._advise(out, Route.EMERGENCY, ctx, list(codes), alert=False)
                return out
            raised = RedFlagResult(Route.EMERGENCY, (), -1)
            out = self.handle(raised, ctx, source="guard", reason_codes=list(codes), ai=ai)
            log_event("escalation.inbound_health", escalation_id=out.escalation_id)
            return out
        before = ctx.latch.route
        route = ctx.latch.update(Route.NURSE_REVIEW)
        out = EscalationOutcome(route=route, acted=False, result_route=Route.NURSE_REVIEW)
        if before >= Route.NURSE_REVIEW:
            return out  # already with a human at this level or higher: never repeat, never lower
        ctx.seen_codes |= set(codes)
        out.acted = True
        try:
            out.escalation_id = self.store.raise_escalation(
                EscalationRecord(
                    patient_id=ctx.patient_id,
                    conversation_ref=ctx.session.session_ref,
                    channel=ctx.channel,
                    source="guard",
                    severity="review",
                    reason_codes=codes,
                    raised_by_service="safety.inbound",
                    model_id=getattr(verdict, "model_id", None) or "unknown",
                    prompt_version=getattr(verdict, "prompt_version", None) or "unknown",
                )
            )
        except Exception:  # noqa: BLE001 - staff are still alerted below
            out.errors.append("escalation.store_failed")
        self._alert(out, INBOUND_HEALTH_ALERT, "nurse", "review", ctx, list(codes))
        self._alert(out, INBOUND_HEALTH_ALERT, "front_desk", "review", ctx, list(codes))
        self._audit(
            out,
            RedFlagResult(Route.NURSE_REVIEW, (), -1),
            ctx,
            source="guard",
            reasons=list(codes),
            ai={
                "model_id": getattr(verdict, "model_id", None),
                "prompt_version": getattr(verdict, "prompt_version", None),
                "call_id": getattr(verdict, "call_id", None),
                "status": label,
                "source_link": f"turn:{max(len(ctx.history) - 1, 0)}",
            },
        )
        log_event("escalation.inbound_health", escalation_id=out.escalation_id)
        return out

    def _ai_unavailable(self, union, ctx: TurnContext, ai: dict) -> EscalationOutcome:  # noqa: ANN001
        """Classifier uncertain AND the rules found nothing (owner decision 2026-12-04):
        hand-off template with the emergency-numbers safety net, a front-desk alert
        "AI check unavailable — review", latch at NURSE_REVIEW (never routine, never
        auto-handled). NOT the emergency alert or the emergency template. Once per session per
        reason: a long outage does not repeat the message or the alert."""
        before = ctx.latch.route
        route = ctx.latch.update(Route.NURSE_REVIEW)
        reasons = union.reason_codes
        new = set(reasons) - ctx.seen_codes
        ctx.seen_codes |= set(reasons)
        out = EscalationOutcome(route=route, acted=False, result_route=Route.NURSE_REVIEW)
        if not new:
            return out
        out.acted = True
        try:
            out.escalation_id = self.store.raise_escalation(
                EscalationRecord(
                    patient_id=ctx.patient_id,
                    conversation_ref=ctx.session.session_ref,
                    channel=ctx.channel,
                    source="uncertainty",
                    severity="review",
                    reason_codes=tuple(reasons),
                )
            )
        except Exception:  # noqa: BLE001 - staff are still alerted below
            out.errors.append("escalation.store_failed")
        self._alert(out, AI_UNAVAILABLE_ALERT, "front_desk", "review", ctx, reasons)
        if before == Route.ROUTINE and ctx.channel != "sms":
            out.patient_messages.append(
                self._send(ctx, "safety.ai_unavailable_handoff", emergency_slots(self.config))
            )
        self._audit(
            out,
            RedFlagResult(Route.NURSE_REVIEW, (), union.rules.lexicon_version),
            ctx,
            source="uncertainty",
            reasons=reasons,
            ai=ai,
        )
        log_event("escalation.ai_unavailable", escalation_id=out.escalation_id)
        return out

    def handle(
        self,
        result: RedFlagResult,
        ctx: TurnContext,
        *,
        source: str | None = None,
        reason_codes: list[str] | None = None,
        ai: dict | None = None,
        advice_route: Route | None = None,
    ) -> EscalationOutcome:
        """`advice_route` (A-1, ADR 0033 §1): this message's own route when it differs from the
        union with the earlier turns. It lowers only the patient ADVICE for this message, never
        the row, the alerts or the latch."""
        before = ctx.latch.route
        route = ctx.latch.update(result.route)
        reasons = list(reason_codes) if reason_codes is not None else result.reason_codes
        codes = set(reasons)
        new_codes = codes - ctx.seen_codes
        ctx.seen_codes |= codes
        out = EscalationOutcome(route=route, acted=False, result_route=result.route)
        if result.route == Route.ROUTINE:
            return out
        advise = result.route if advice_route is None else min(result.route, advice_route)
        ctx.turn_route = max(ctx.turn_route, advise)
        if not new_codes and result.route <= before:
            # Nothing new for staff (no new row or alert: never repeat, never lower), but THIS
            # message still gets its advice (S-1, owner 2026-12-22).
            self._advise(out, advise, ctx, reasons, alert=False)
            return out
        out.acted = True
        level = result.route
        try:
            out.escalation_id = self.store.raise_escalation(
                EscalationRecord(
                    patient_id=ctx.patient_id,
                    conversation_ref=ctx.session.session_ref,
                    channel=ctx.channel,
                    source=source or ("uncertainty" if result.error else "rules"),
                    severity=SEVERITY[level],
                    reason_codes=tuple(reasons),
                    lexicon_version=result.lexicon_version if result.lexicon_version >= 0 else None,
                    model_id=(ai or {}).get("model_id"),
                    prompt_version=(ai or {}).get("prompt_version"),
                )
            )
        except Exception:  # noqa: BLE001 - staff are still alerted below
            out.errors.append("escalation.store_failed")
            log_event("escalation.store_failed", reason_code="escalation.store_failed")

        for audience in AUDIENCES[level]:
            self._alert(out, ALERT_KIND[level], audience, SEVERITY[level], ctx, reasons)

        self._advise(out, advise, ctx, reasons, alert=True)
        self._audit(out, result, ctx, source=source, reasons=reasons, ai=ai)
        log_event(
            "escalation.raised",
            escalation_id=out.escalation_id,
            route_code=level.name.lower(),
            hit_count=len(result.hits),
        )
        return out

    def _advise(self, out: EscalationOutcome, level: Route, ctx: TurnContext,
                reasons: list[str], *, alert: bool) -> None:  # fmt: skip
        """The patient advice for THIS message (S-1, owner 2026-12-22): every message whose
        route is EMERGENCY gets the emergency template (1122/115) and the hand-off offer, every
        URGENT one the urgent notice, even if an escalation is already open; once per message
        (`ctx.advised`; a call's partials and final are one message). Never the emergency
        message for an urgent route. While staff hold the conversation nothing is sent (staff
        are alerted; never an auto-reply, owner 2026-12-22)."""
        if ctx.session.human_takeover:
            return
        if level == Route.EMERGENCY and "emergency" not in ctx.advised:
            ctx.advised.add("emergency")
            emergency = self._send(ctx, "safety.emergency_advice", emergency_slots(self.config))
            out.patient_messages.append(emergency)
            fallback = None
            if not emergency.allowed:
                # No approved emergency template (or it was blocked): the staff alerts already
                # went out; the patient gets the approved AI-unavailable hand-off, which carries
                # "If this is an emergency, call …" (owner 2026-12-04).
                self._alert(
                    out, EMERGENCY_TEMPLATE_BLOCKED_ALERT, "front_desk", "emergency", ctx,
                    [*reasons, emergency.reason_code],
                )  # fmt: skip
                if ctx.channel != "sms":
                    fallback = self._send(
                        ctx, "safety.ai_unavailable_handoff", emergency_slots(self.config)
                    )
                    out.patient_messages.append(fallback)
            if ctx.channel != "sms" and not (fallback and fallback.allowed):
                out.patient_messages.append(self._send(ctx, "safety.handoff_offer", {}))
            if alert:
                self._alert(out, "handoff_offered", "front_desk", "emergency", ctx, reasons)
        elif level == Route.URGENT_REVIEW and not ({"urgent", "emergency"} & ctx.advised):
            ctx.advised.add("urgent")
            out.patient_messages.append(
                self._send(
                    ctx,
                    "safety.urgent_review_notice",
                    {"clinic_phone": config_slot(self.config, "clinic_phone")},
                )
            )

    def _audit(
        self,
        out: EscalationOutcome,
        result: RedFlagResult,
        ctx: TurnContext,
        *,
        source: str | None = None,
        reasons: list[str] | None = None,
        ai: dict | None = None,
    ) -> None:
        if self.audit is None:
            return
        try:
            self.audit.write(
                AuditEntry(
                    actor_type="service",
                    actor_id="safety.redflag",
                    action="escalation.raised",
                    entity_type="escalation",
                    entity_id=out.escalation_id,
                    patient_id=ctx.patient_id,
                    details={
                        "route": result.route.name.lower(),
                        "session_route": out.route.name.lower(),
                        "reason_codes": list(
                            reasons if reasons is not None else result.reason_codes
                        ),
                        "source": source or ("uncertainty" if result.error else "rules"),
                        "lexicon_version": result.lexicon_version,
                        "channel": ctx.channel,
                        "partial": result.partial,
                        "gate": [d.reason_code for d in out.patient_messages],
                        **({"ai": ai} if ai else {}),
                    },
                )
            )
        except Exception:  # noqa: BLE001 - the escalation itself stands (fail toward humans)
            out.errors.append("audit.write_failed")
            log_event("escalation.audit_failed", escalation_id=out.escalation_id)

    def _send(self, ctx: TurnContext, key: str, slots: dict[str, SystemSlot]) -> GateDecision:
        try:
            return self.sender.send(
                OutboundMessage(
                    channel=ctx.channel,
                    language=ctx.language,
                    template_key=key,
                    slots=slots,
                    session=ctx.session,
                    recipient=ctx.recipient,
                    patient_id=ctx.patient_id,
                )
            )
        except Exception:  # noqa: BLE001
            return GateDecision(False, "escalation.send_error")

    def _alert(self, out, kind, audience, severity, ctx, reasons) -> None:  # noqa: ANN001
        try:
            self.alerts.alert(
                Alert(
                    kind=kind,
                    audience=audience,
                    severity=severity,
                    session_ref=ctx.session.session_ref,
                    patient_id=ctx.patient_id,
                    reason_codes=tuple(reasons),
                    escalation_id=out.escalation_id,
                )
            )
            out.alerts.append(f"{kind}:{audience}")
        except Exception:  # noqa: BLE001
            out.errors.append(f"alert_failed:{audience}")
            log_event("escalation.alert_failed", reason_code=kind)
