"""Ports for the safety core: audit, staff alerts, escalation store, transports (ADR 0013).

In-memory implementations serve tests and the eval harness; Postgres implementations
(`services.safety.pg`) write to the existing `clinic.audit_log` and `clinic.escalations` tables.
Nothing here stores message text: audit details carry ids, codes and hashes only (H11-C6).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class AuditEntry:
    actor_type: str  # service | system | user | ai
    actor_id: str
    action: str
    entity_type: str
    entity_id: str | None = None
    patient_id: uuid.UUID | None = None
    details: dict[str, Any] = field(default_factory=dict, hash=False)
    # Rule 4: an `ai` entry carries the model id, prompt version and source links (audit_log
    # CHECK `audit_log_ai_traceable`); written to their own columns by the Postgres sink.
    model_id: str | None = None
    prompt_version: str | None = None
    source_links: tuple[str, ...] | None = None


class AuditSink(Protocol):
    def write(self, entry: AuditEntry) -> None:  # raises on failure
        ...


class InMemoryAuditSink:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []
        self.fail = False  # fault injection (H15-C3)

    def write(self, entry: AuditEntry) -> None:
        if self.fail:
            raise RuntimeError("audit write failed (injected)")
        self.entries.append(entry)


@dataclass(frozen=True)
class Alert:
    # red_flag_emergency | red_flag_urgent_review | red_flag_review | handoff_offered |
    # outbound_blocked | identity_locked | ai_check_unavailable | emergency_template_unavailable
    kind: str
    audience: str  # front_desk | clinician | nurse
    severity: str  # emergency | urgent | review | info
    session_ref: str
    patient_id: uuid.UUID | None
    reason_codes: tuple[str, ...]
    escalation_id: str | None = None
    raised_at: dt.datetime = field(default_factory=lambda: dt.datetime.now(dt.UTC))


class AlertSink(Protocol):
    def alert(self, alert: Alert) -> None: ...


class InMemoryAlertSink:
    """Phase 6 replaces this with the staff console queue (Postgres + Valkey notify)."""

    def __init__(self) -> None:
        self.alerts: list[Alert] = []

    def alert(self, alert: Alert) -> None:
        self.alerts.append(alert)


@dataclass(frozen=True)
class EscalationRecord:
    patient_id: uuid.UUID | None
    conversation_ref: str
    channel: str  # chat | web | sms | voice
    source: str  # rules | classifier | uncertainty | guard
    severity: str  # emergency | urgent | review
    reason_codes: tuple[str, ...]
    raised_by_service: str = "safety.redflag"
    lexicon_version: int | None = None
    model_id: str | None = None  # required by the table for source classifier | guard (rule 4)
    prompt_version: str | None = None


class EscalationStore(Protocol):
    def raise_escalation(self, rec: EscalationRecord) -> str: ...


class InMemoryEscalationStore:
    """Append-only: there is deliberately no update, delete or resolve method (rule 2)."""

    def __init__(self) -> None:
        self._rows: list[tuple[str, EscalationRecord]] = []

    def raise_escalation(self, rec: EscalationRecord) -> str:
        eid = str(uuid.uuid4())
        self._rows.append((eid, rec))
        return eid

    @property
    def rows(self) -> tuple[tuple[str, EscalationRecord], ...]:
        return tuple(self._rows)


class Transport(Protocol):
    """Delivers an already-gated message. Only OutboundSender may call deliver()."""

    def deliver(self, recipient: str, text: str, *, message_id: str) -> None: ...


class InMemoryTransport:
    """Chat/web/voice stand-in, and the mock SMS outbox (ADR 0008): nothing leaves the process."""

    def __init__(self, channel: str) -> None:
        self.channel = channel
        self.sent: list[tuple[str, str, str]] = []  # (message_id, recipient, text)
        self.fail = False

    def deliver(self, recipient: str, text: str, *, message_id: str) -> None:
        if self.fail:
            raise RuntimeError("transport failed (injected)")
        self.sent.append((message_id, recipient, text))
