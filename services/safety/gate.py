"""The outbound gate: one server-side check for every patient message on every channel.

CLAUDE.md rule 1, H03-C3/C4/C5/C6, H04-C1/C3, H05-C1, H15-C3 (ADR 0013). `OutboundSender.send()`
is the only path to a transport; it calls `OutboundGate.check()` first. A message is delivered
only if every check passes:

1. channel known; session not under human takeover;
2. template approved and current (TemplateStore.current: the database in production, which
   also decides whether a seed-profile approval may take effect), allowed on this channel;
3. PHI templates only for the session's verified patient (identity verification);
4. every declared slot present, no extra slots, each a verified `SystemSlot` (minted only by DB
   lookups, configuration readers, validated date/time parsers or the OTP generator) of the
   declared type, and valid;
5. rendered display/TTS forms scanned by the deterministic detectors (drug, dose, diagnosis,
   prescription) and the widened checks (result disclosure, reassurance, "no need to come in",
   medication changes, "you don't have ..."; `advice_detectors`, H03-C11, ADR 0023 §1);
6. any non-template text needs the runtime model guard; until Phase 5 part 2 there is none, so
   such messages are BLOCKED; patient text (`PatientText`) is never accepted as extra text;
7. the gate decision is written to the audit log BEFORE delivery; if that write fails, the
   message is not sent (H15-C3).

Fail closed: any exception = blocked (`gate.error`), logged with codes only, routed to a human.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from services.api.log import log_event
from services.safety import advice_detectors, detectors
from services.safety.config import SafetyConfig
from services.safety.ports import Alert, AlertSink, AuditEntry, AuditSink, Transport
from services.safety.provenance import PatientText, SystemSlot
from services.safety.slots import SLOT_TYPES, SlotError, check_slot
from services.safety.templates.registry import TemplateError, TemplateStore

CHANNELS = ("chat", "web", "sms", "voice")

# The ONE narrow exception to the drug-name check (owner conditions 2026-12-08, ADR 0029 §7):
# the voice read-back template with exactly one `drug_name` slot. Only the formulary drug name in
# that slot is exempt from `content.drug_name`; every other check (dose, frequency, diagnosis,
# prescription, H03-C11) still runs on the full rendered text, and the drug-name check still runs
# on the template text around the slot. Every other template still blocks drug names.
DRUG_READBACK_KEY = "voice.drug_readback"
DRUG_READBACK_SLOTS = {"drug_name": "drug_name"}
DRUG_NAME_CODES = frozenset({"content.drug_name"})


@dataclass(frozen=True)
class SessionContext:
    session_ref: str
    verified_patient_id: uuid.UUID | None = None
    human_takeover: bool = False


@dataclass(frozen=True)
class OutboundMessage:
    channel: str
    language: str  # en | ur
    template_key: str
    slots: Mapping[str, SystemSlot]
    session: SessionContext
    recipient: str  # system value: session id or registered phone (never patient-typed)
    patient_id: uuid.UUID | None = None
    extra_text: str | None = None  # any non-template text (staff reply, summary ...)
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    reason_code: str
    text: str | None = None  # the exact text to deliver (display form, or TTS form on voice)
    display: str | None = None
    tts: str | None = None
    content_sha256: str | None = None


class RuntimeGuard(Protocol):
    """Phase 5 part 2: model guard over non-template text.

    Returns safe | unsafe | controversial | error."""

    model_id: str

    def check(self, text: str) -> str: ...


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class OutboundGate:
    def __init__(
        self,
        registry: TemplateStore,
        config: SafetyConfig,
        audit: AuditSink,
        alerts: AlertSink,
        runtime_guard: RuntimeGuard | None = None,
    ) -> None:
        self.registry = registry
        self.config = config
        self.audit = audit
        self.alerts = alerts
        self.runtime_guard = runtime_guard

    def _render(
        self, text: str, msg: OutboundMessage, slot_types: dict[str, str], form: str
    ) -> str:
        out = text
        for name, typ in slot_types.items():
            sv = msg.slots[name]
            rendered = SLOT_TYPES[typ].render(sv.value, msg.language, form, self.config)
            out = out.replace("{" + name + "}", rendered)
        return out

    def _decide(self, msg: OutboundMessage) -> GateDecision:
        if msg.channel not in CHANNELS:
            return GateDecision(False, "gate.unknown_channel")
        if msg.language not in ("en", "ur"):
            return GateDecision(False, "gate.unknown_language")
        if msg.session.human_takeover:
            return GateDecision(False, "gate.human_takeover")
        try:
            t, _approval = self.registry.current(msg.template_key)
        except TemplateError as exc:
            return GateDecision(False, exc.code)
        if msg.channel not in t.channels:
            return GateDecision(False, "template.channel_not_allowed")
        if t.phi_level == "phi" and (
            msg.session.verified_patient_id is None
            or msg.patient_id is None
            or msg.session.verified_patient_id != msg.patient_id
        ):
            return GateDecision(False, "identity.not_verified_for_patient")
        if set(msg.slots) != set(t.slots):
            return GateDecision(False, "slot.set_mismatch")
        try:
            for name, typ in t.slots.items():
                check_slot(typ, msg.slots[name], self.config)
        except SlotError as exc:
            return GateDecision(False, exc.code)
        forms = t.forms[msg.language]
        display = self._render(forms.display, msg, t.slots, "display")
        tts = self._render(forms.tts, msg, t.slots, "tts")
        if msg.extra_text is not None:
            if isinstance(msg.extra_text, PatientText) or not isinstance(msg.extra_text, str):
                return GateDecision(False, "gate.patient_text_echo")
            if self.runtime_guard is None:
                return GateDecision(False, "guard.unavailable_non_template_text")
            # Part 2 wires the real guard here; anything but `safe` blocks.
            if self.runtime_guard.check(msg.extra_text) != "safe":
                return GateDecision(False, "guard.not_safe")
            display = f"{display} {msg.extra_text}"
            tts = f"{tts} {msg.extra_text}"
        readback = msg.template_key == DRUG_READBACK_KEY and dict(t.slots) == DRUG_READBACK_SLOTS
        masked: tuple[str, ...] = ()
        if readback:  # the template text around the slot: still no drug names at all
            masked = (
                forms.display.replace("{drug_name}", " "),
                forms.tts.replace("{drug_name}", " "),
            )
        for text in (display, tts):
            # H03-C5 detectors, then the widened result-disclosure / reassurance checks (H03-C11)
            if readback:  # exempt ONLY the drug-name finding, ONLY for this template + slot
                findings = [
                    f
                    for f in (*detectors.scan(text), *advice_detectors.scan(text))
                    if f.code not in DRUG_NAME_CODES
                ]
            else:  # unchanged for every other template
                findings = detectors.scan(text) or advice_detectors.scan(text)
            if findings:
                return GateDecision(False, findings[0].code)
        for text in masked:
            findings = [*detectors.scan(text), *advice_detectors.scan(text)]
            if findings:
                return GateDecision(False, findings[0].code)
        text = tts if msg.channel == "voice" else display
        return GateDecision(True, "pass", text, display, tts, _sha(text))

    def check(self, msg: OutboundMessage) -> GateDecision:
        try:
            decision = self._decide(msg)
        except Exception:  # noqa: BLE001 - fail closed (rule 1, H03-C6)
            decision = GateDecision(False, "gate.error")
        try:
            self.audit.write(
                AuditEntry(
                    actor_type="service",
                    actor_id="safety.gate",
                    action="patient_message.gate",
                    entity_type="patient_message",
                    entity_id=msg.message_id,
                    patient_id=msg.patient_id,
                    details={
                        "result": "pass" if decision.allowed else "block",
                        "reason_code": decision.reason_code,
                        "channel": msg.channel,
                        "language": msg.language,
                        "template_key": msg.template_key,
                        "content_sha256": decision.content_sha256,
                        "session_ref_sha256": _sha(msg.session.session_ref),
                    },
                )
            )
        except Exception:  # noqa: BLE001 - no audit, no send (H15-C3)
            decision = GateDecision(False, "audit.write_failed")
        if not decision.allowed:
            log_event(
                "gate.blocked",
                message_id=msg.message_id,
                reason_code=decision.reason_code,
                channel_code=msg.channel,
            )
            self._route_to_human(msg, decision.reason_code)
        return decision

    def _route_to_human(self, msg: OutboundMessage, reason: str) -> None:
        try:
            self.alerts.alert(
                Alert(
                    kind="outbound_blocked",
                    audience="front_desk",
                    severity="urgent",
                    session_ref=msg.session.session_ref,
                    patient_id=msg.patient_id,
                    reason_codes=(reason,),
                )
            )
        except Exception:  # noqa: BLE001 - the block itself stands; logged
            log_event("gate.alert_failed", message_id=msg.message_id)


class OutboundSender:
    """The single sender. Every channel adapter goes through send(); nothing else delivers."""

    def __init__(self, gate: OutboundGate, transports: Mapping[str, Transport]) -> None:
        self.gate = gate
        self.transports = dict(transports)

    def send(self, msg: OutboundMessage) -> GateDecision:
        decision = self.gate.check(msg)
        if not decision.allowed:
            return decision
        try:
            self.transports[msg.channel].deliver(
                msg.recipient, decision.text or "", message_id=msg.message_id
            )
        except Exception:  # noqa: BLE001 - not delivered: tell a human
            log_event(
                "outbound.delivery_failed", message_id=msg.message_id, channel_code=msg.channel
            )
            self.gate._route_to_human(msg, "transport.failed")
            return GateDecision(False, "transport.failed")
        return decision
