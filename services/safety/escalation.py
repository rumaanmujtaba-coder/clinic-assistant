"""Escalation actions for red-flag routes (CLAUDE.md rules 1 + 2; H02-C3, H10-C3; ADR 0013 §2, §4).

EMERGENCY (true emergencies only):
  1. escalation row (severity `emergency`, source rules);
  2. alert the front desk AND a clinician;
  3. approved emergency template to the patient (EN/UR; display on text channels, TTS form on
     voice), emergency numbers from configuration (default Rescue 1122, Edhi 115);
  4. offer an immediate human handoff (approved template + front-desk handoff alert).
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


@dataclass
class EscalationOutcome:
    route: Route  # the session (latched) route after this turn
    acted: bool
    result_route: Route = Route.ROUTINE  # this turn's own route
    escalation_id: str | None = None
    errors: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    patient_messages: list[GateDecision] = field(default_factory=list)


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
        result = evaluate(raw, partial=partial, history=tuple(ctx.history))
        if not partial and isinstance(raw, str):
            ctx.history.append(raw)
        return self.handle(result, ctx)

    def handle(self, result: RedFlagResult, ctx: TurnContext) -> EscalationOutcome:
        before = ctx.latch.route
        route = ctx.latch.update(result.route)
        codes = set(result.reason_codes)
        new_codes = codes - ctx.seen_codes
        ctx.seen_codes |= codes
        out = EscalationOutcome(route=route, acted=False, result_route=result.route)
        if result.route == Route.ROUTINE:
            return out
        if not new_codes and result.route <= before:
            return out  # nothing new: never repeat, never lower
        out.acted = True
        level = result.route
        try:
            out.escalation_id = self.store.raise_escalation(
                EscalationRecord(
                    patient_id=ctx.patient_id,
                    conversation_ref=ctx.session.session_ref,
                    channel=ctx.channel,
                    source="uncertainty" if result.error else "rules",
                    severity=SEVERITY[level],
                    reason_codes=tuple(result.reason_codes),
                    lexicon_version=result.lexicon_version if result.lexicon_version >= 0 else None,
                )
            )
        except Exception:  # noqa: BLE001 - staff are still alerted below
            out.errors.append("escalation.store_failed")
            log_event("escalation.store_failed", reason_code="escalation.store_failed")

        for audience in AUDIENCES[level]:
            self._alert(out, ALERT_KIND[level], audience, SEVERITY[level], ctx, result.reason_codes)

        # Patient messages only when the session route rises (no repeats, never the emergency
        # message for an urgent-only route).
        if route > before:
            if level == Route.EMERGENCY:
                out.patient_messages.append(
                    self._send(ctx, "safety.emergency_advice", emergency_slots(self.config))
                )
                if ctx.channel != "sms":
                    out.patient_messages.append(self._send(ctx, "safety.handoff_offer", {}))
                self._alert(
                    out, "handoff_offered", "front_desk", "emergency", ctx, result.reason_codes
                )
            elif level == Route.URGENT_REVIEW:
                out.patient_messages.append(
                    self._send(
                        ctx,
                        "safety.urgent_review_notice",
                        {"clinic_phone": config_slot(self.config, "clinic_phone")},
                    )
                )
        self._audit(out, result, ctx)
        log_event(
            "escalation.raised",
            escalation_id=out.escalation_id,
            route_code=level.name.lower(),
            hit_count=len(result.hits),
        )
        return out

    def _audit(self, out: EscalationOutcome, result: RedFlagResult, ctx: TurnContext) -> None:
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
                        "reason_codes": list(result.reason_codes),
                        "lexicon_version": result.lexicon_version,
                        "channel": ctx.channel,
                        "partial": result.partial,
                        "gate": [d.reason_code for d in out.patient_messages],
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
