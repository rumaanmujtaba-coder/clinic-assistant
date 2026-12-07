"""Staff-written messages to patients (owner decision 2026-12-07, ADR 0022).

- `POST /frontdesk/messages`: a front-desk user writes to a patient. The text is human-authored
  and audited. It is sent ONLY if the deterministic detectors AND guard B pass
  (`guard.check_staff_text`); otherwise it is recorded as blocked and staff are told why
  ("Clinical advice must come from a clinician — please phone the patient", or the check is
  unavailable: phone the patient). Fail closed: no guard, no send.
- `GET /frontdesk/messages`: the history for one patient (front desk, admin).
- `GET /patient/messages`: the delivery channel. A verified patient session sees ONLY its own
  patient's messages whose gate result is `pass` (re-checked at the point of effect), and each
  showing is audited. Never SMS: SMS carries only clinic, date and time (H11-C3).

The guard B verdict (label, model id, prompt version, call id) goes into the audit entry of the
gate decision (rule 4). Message text is stored only in `clinic.staff_messages`, never logged.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from services.api.log import log_event
from services.frontdesk.api import Conn, FrontDesk, FrontDeskRead, Verified
from services.frontdesk.outbound import PgOutbound
from services.safety.ports import Alert, AuditEntry
from services.staff_messages.guard import StaffCheck, StaffGuardProvider, check_staff_text

staff = APIRouter(prefix="/frontdesk", tags=["frontdesk"])
patient = APIRouter(prefix="/patient", tags=["patient"])


def get_staff_guard(request: Request) -> object | None:
    """The process-wide guard B, or None while it is unavailable (the message then blocks)."""
    provider = getattr(request.app.state, "staff_guard_provider", None)
    if provider is None:
        return None
    try:
        return provider.get() if isinstance(provider, StaffGuardProvider) else provider()
    except Exception:  # noqa: BLE001 - no guard = blocked
        return None


StaffGuard = Annotated[object | None, Depends(get_staff_guard)]


class StaffMessageIn(BaseModel):
    patient_id: uuid.UUID
    body: str = Field(min_length=1, max_length=1000)


def _audit_details(chk: StaffCheck, length: int) -> dict[str, Any]:
    d: dict[str, Any] = {
        "result": chk.result,
        "reason_code": chk.reason_code,
        "block_kind": chk.block_kind,
        "detector_codes": list(chk.detector_codes),
        "human_authored": True,
        "length": length,
        "guard": None,
    }
    if chk.verdict is not None:
        v = chk.verdict
        d["guard"] = {
            "label": v.label,
            "reason": v.reason,
            "model_id": v.model_id,
            "prompt_version": v.prompt_version,
            "call_id": v.call_id,
        }
    return d


@staff.post("/messages")
def send_staff_message(
    body: StaffMessageIn, conn: Conn, user: FrontDesk, guard: StaffGuard
) -> dict[str, Any]:
    text = body.body.strip()
    if not text:
        raise HTTPException(422, "empty")
    known = conn.execute("SELECT 1 FROM clinic.patients WHERE id = %s", (body.patient_id,))
    if known.fetchone() is None:
        raise HTTPException(404, "not_found")
    chk = check_staff_text(text, guard)  # detectors first; guard B only if they pass
    with conn.transaction():  # the message, its gate decision and the audit entry: all or nothing
        mid = conn.execute(
            "INSERT INTO clinic.staff_messages (patient_id, author_id, body_text, gate_result, "
            "gate_reason_code) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (body.patient_id, user.id, text, chk.result, chk.reason_code),
        ).fetchone()[0]
        out = PgOutbound(conn)
        out.audit.write(
            AuditEntry(
                "user",
                str(user.id),
                "staff_message.gate",
                "staff_message",
                str(mid),
                body.patient_id,
                _audit_details(chk, len(text)),
            )
        )
        if chk.verdict is not None:  # the guard B verdict is an AI output: traceable (rule 4)
            v = chk.verdict
            conn.execute(
                "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, "
                "entity_id, patient_id, model_id, prompt_version, source_links, details) "
                "VALUES ('ai', 'safety.outbound_guard_b', 'staff_message.guard_b', "
                "'staff_message', %s, %s, %s, %s, %s, %s)",
                (
                    str(mid),
                    body.patient_id,
                    v.model_id,
                    v.prompt_version,
                    Jsonb([f"staff_message:{mid}"]),
                    Jsonb({"label": v.label, "reason": v.reason, "call_id": v.call_id}),
                ),
            )
        if chk.result != "pass":
            out.alerts.alert(
                Alert(
                    "staff_message_blocked",
                    "front_desk",
                    "info",
                    f"staff-message:{mid}",
                    body.patient_id,
                    (chk.reason_code,),
                )
            )
    log_event("staff_message.recorded", message_id=mid, reason_code=chk.reason_code)
    return {
        "id": mid,
        "status": "sent" if chk.result == "pass" else "blocked",
        "reason_code": chk.reason_code,
        "block_kind": chk.block_kind,
        "human_authored": True,
    }


def _block_kind(result: str, reason: str) -> str | None:
    if result == "pass":
        return None
    clinical = reason.startswith("content.") or reason == "guard.not_safe"
    return "clinical" if clinical else "unavailable"


@staff.get("/messages")
def list_staff_messages(conn: Conn, _: FrontDeskRead, patient_id: uuid.UUID) -> list[dict]:
    rows = conn.execute(
        "SELECT m.id, m.patient_id, u.display_name, m.body_text, m.gate_result, "
        "m.gate_reason_code, m.created_at FROM clinic.staff_messages m "
        "JOIN clinic.users u ON u.id = m.author_id WHERE m.patient_id = %s "
        "ORDER BY m.created_at DESC LIMIT 100",
        (patient_id,),
    ).fetchall()
    return [
        {
            "id": r[0],
            "patient_id": r[1],
            "author": r[2],
            "body": r[3],
            "status": "sent" if r[4] == "pass" else "blocked",
            "reason_code": r[5],
            "block_kind": _block_kind(r[4], r[5]),
            "human_authored": True,
            "created_at": r[6],
        }
        for r in rows
    ]


class PatientMessageOut(BaseModel):
    id: uuid.UUID
    body: str
    created_at: Any


@patient.get("/messages", response_model=list[PatientMessageOut])
def my_messages(conn: Conn, ps: Verified) -> list[PatientMessageOut]:
    """Delivery: only this session's patient, only messages that passed the gate."""
    rows = conn.execute(
        "SELECT id, body_text, created_at FROM clinic.staff_messages "
        "WHERE patient_id = %s AND gate_result = 'pass' AND human_authored "
        "ORDER BY created_at DESC LIMIT 50",
        (ps.patient_id,),
    ).fetchall()
    if rows:
        PgOutbound(conn).audit.write(  # no audit, no showing: an audit failure raises here
            AuditEntry(
                "service",
                "frontdesk.patient_web",
                "staff_message.shown",
                "staff_message",
                None,
                ps.patient_id,
                {
                    "message_ids": [str(r[0]) for r in rows],
                    "channel": "web",
                    "patient_session": True,
                },
            )
        )
    return [PatientMessageOut(id=r[0], body=r[1], created_at=r[2]) for r in rows]
