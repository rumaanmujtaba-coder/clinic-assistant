"""Outbound patient messages from the front-desk paths, through the ONE outbound gate (rule 1).

`PgOutbound.send_template()` builds an `OutboundMessage` from an approved template key and
system-minted slots, and hands it to `OutboundSender` (gate first, audit before delivery). The
transports below are the only writers of `patient_messages` / `sms_mock_outbox` here, and they
run only after the gate passed. The database re-checks the template (queue_patient_message,
record_gate_result, sms_mock_effect_check), so a template that stopped being current between the
gate and the write is still refused.

- `sms`: mock SMS outbox (ADR 0008): nothing leaves the machine.
- `web`: the rendered text is returned to the verified web session that asked for it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from services.safety.config import SafetyConfig, load_config
from services.safety.gate import (
    GateDecision,
    OutboundGate,
    OutboundMessage,
    OutboundSender,
    SessionContext,
)
from services.safety.pg import PgAlertSink, PgAuditSink, PgTemplateStore
from services.safety.provenance import SystemSlot


@dataclass(frozen=True)
class _Pending:
    template_key: str
    patient_id: uuid.UUID | None
    channel: str


def _slot_json(slots: Mapping[str, SystemSlot]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, sv in slots.items():
        v = sv.value
        out[name] = v.isoformat() if isinstance(v, dt.date | dt.time) else str(v)
    return out


class _PgTransport:
    """Records a gated message in patient_messages (queued -> gate pass -> sent) and, for SMS,
    in the mock outbox. Called only by OutboundSender after OutboundGate passed the message."""

    def __init__(self, owner: PgOutbound, channel: str) -> None:
        self.owner = owner
        self.channel = channel

    def deliver(self, recipient: str, text: str, *, message_id: str) -> None:
        p = self.owner._pending[message_id]
        conn = self.owner.conn
        with conn.transaction():
            tv = conn.execute(
                "SELECT tv.id FROM clinic.template_versions tv JOIN clinic.templates t "
                "ON t.id = tv.template_id WHERE t.key = %s AND tv.state = 'approved'",
                (p.template_key,),
            ).fetchone()
            if tv is None:
                raise RuntimeError("template.not_current")
            conn.execute(
                "INSERT INTO clinic.patient_messages (id, patient_id, channel, kind, "
                "template_version_id, slot_values, origin) "
                "VALUES (%s, %s, %s, 'template', %s, %s, 'system')",
                (
                    message_id,
                    p.patient_id,
                    self.channel,
                    tv[0],
                    Jsonb(self.owner._slot_values.get(message_id, {})),
                ),
            )
            conn.execute("SELECT clinic.queue_patient_message(%s)", (message_id,))
            result = conn.execute(
                "SELECT clinic.record_gate_result(%s, 'pass', 'pass')", (message_id,)
            ).fetchone()[0]
            if result != "pass":
                raise RuntimeError("template.not_current")
            if self.channel == "sms":
                conn.execute(
                    "INSERT INTO clinic.sms_mock_outbox (patient_message_id, to_number, "
                    "template_key, rendered_text) VALUES (%s, %s, %s, %s)",
                    (message_id, recipient, p.template_key, text),
                )


class _RecordingSender(OutboundSender):
    """OutboundSender that tells the Postgres transports which template and patient a gated
    message belongs to (the Transport protocol only carries recipient, text and message id).
    Every caller, including `IdentityVerifier`, goes through `send()`: gate first, always."""

    def __init__(self, owner: PgOutbound, gate: OutboundGate, transports: dict) -> None:
        super().__init__(gate, transports)
        self.owner = owner

    def send(self, msg: OutboundMessage) -> GateDecision:
        self.owner._pending[msg.message_id] = _Pending(
            msg.template_key, msg.patient_id, msg.channel
        )
        self.owner._slot_values[msg.message_id] = _slot_json(msg.slots)
        try:
            return super().send(msg)
        finally:
            self.owner._pending.pop(msg.message_id, None)
            self.owner._slot_values.pop(msg.message_id, None)


class PgOutbound:
    """One per request/connection. `conn` must be an autocommit `clinic_app` connection."""

    def __init__(self, conn: psycopg.Connection, config: SafetyConfig | None = None) -> None:
        self.conn = conn
        self.config = config or load_config()
        self.audit = PgAuditSink(conn)
        self.alerts = PgAlertSink(conn)
        self.gate = OutboundGate(
            PgTemplateStore(conn, deploy_profile=self.config.deploy_profile),
            self.config,
            self.audit,
            self.alerts,
            runtime_guard=None,  # no runtime model guard in part 2a: non-template text blocks
        )
        self._pending: dict[str, _Pending] = {}
        self._slot_values: dict[str, dict[str, Any]] = {}
        self.sender = _RecordingSender(
            self, self.gate, {"sms": _PgTransport(self, "sms"), "web": _PgTransport(self, "web")}
        )

    def send_template(
        self,
        *,
        channel: str,
        language: str,
        template_key: str,
        slots: Mapping[str, SystemSlot],
        recipient: str,
        session: SessionContext,
        patient_id: uuid.UUID | None,
    ) -> GateDecision:
        msg = OutboundMessage(
            channel=channel,
            language=language,
            template_key=template_key,
            slots=slots,
            session=session,
            recipient=recipient,
            patient_id=patient_id,
        )
        return self.sender.send(msg)
