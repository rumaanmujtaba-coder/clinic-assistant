"""Nurse triage console (Phase 8, ADR 0024; H02-C1, H02-C2).

- `GET /triage/drafts` (nurse, clinician): DRAFT triage results with the intake answers (closed
  codes), the patient's own complaint words, the proposed level, its rationale codes and the
  conversation's escalations. Staff only: the patient never sees the level.
- `POST /triage/{id}/confirm` (nurse, clinician): confirm the proposed level, or change it with
  a reason. Only through `clinic.confirm_triage` (SECURITY DEFINER, audited); Postgres refuses
  a level below an open escalation (H02-C2) and anything but a draft.

The proposal is a snapshot; the floor is live (owner bug E-x: an emergency raised after the
draft was written, or on the patient's other conversation/call, left the stored proposal below
the floor, so "confirm" was always refused). The console therefore serves the proposal RAISED to
the current floor (`raised_to_floor` + rationale code `raised_to_floor.<floor>`) and offers only
levels at or above the floor. Confirming that raised level goes through the same audited
`confirm_triage` change path (draft rejected, new staff result approved, `replaces` set) with an
automatic reason; the stored draft row is never edited. Nothing here lowers a level (rule 2).
No model is called here.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from services.api.auth import CurrentUser, require_roles
from services.api.log import log_event
from services.frontdesk.api import Conn
from services.intake import flow

router = APIRouter(prefix="/triage", tags=["triage"])
Nurse = Annotated[CurrentUser, Depends(require_roles("nurse", "clinician"))]

_DRAFTS = """
SELECT t.id, t.urgency, t.rationale, t.created_at, t.intake_ref, t.patient_id,
       pa.given_name || ' ' || pa.family_name, pa.mrn, c.id,
       (SELECT array_agg(e.severity ORDER BY e.raised_at) FROM clinic.escalation_status e
         WHERE e.is_open AND (e.conversation_ref = t.intake_ref
               OR (t.patient_id IS NOT NULL AND e.patient_id = t.patient_id))),
       clinic.triage_floor(t.intake_ref, t.patient_id)
  FROM clinic.triage_results t
  LEFT JOIN clinic.patients pa ON pa.id = t.patient_id
  LEFT JOIN clinic.chat_conversations c ON c.ref = t.intake_ref
 WHERE t.state = 'draft'
 ORDER BY greatest(clinic.triage_level_rank(t.urgency),
                   clinic.triage_level_rank(clinic.triage_floor(t.intake_ref, t.patient_id))) DESC,
          t.created_at
"""


def _intake(conn: psycopg.Connection, conversation_id: uuid.UUID | None, tid: uuid.UUID) -> dict:
    if conversation_id is None:
        return {"answers": {}, "complaint": None}
    rows = conn.execute(
        "SELECT a.question, a.answer_code, m.body_text FROM clinic.intake_answers a "
        "LEFT JOIN clinic.chat_messages m ON m.id = a.chat_message_id "
        "WHERE a.conversation_id = %s AND a.id <= (SELECT id FROM clinic.intake_answers "
        "WHERE triage_result_id = %s) ORDER BY a.id",
        (conversation_id, tid),
    ).fetchall()
    answers: dict[str, str | None] = {}
    complaint = None
    for q, code, body in rows:
        if q == "complaint":
            answers, complaint = {}, body
        elif q != "complete":
            answers[q] = code or "unknown"
    return {"answers": answers, "complaint": complaint}


def floor_reason(floor: str) -> str:
    """The automatic reason recorded when a nurse confirms a proposal raised to the floor."""
    return f"raised to the escalation floor: {floor} escalation open (H02-C2)"


def served(stored: str, rationale: list[str], floor: str) -> dict[str, Any]:
    """What the console shows for one draft: never below the floor; the levels it may offer."""
    level, why = flow.raise_to_floor(stored, rationale, floor)
    return {
        "proposed": level,
        "stored_proposed": stored,
        "raised_to_floor": level != stored,
        "rationale": why,
        "floor": floor,
        "allowed_levels": list(flow.LEVELS[flow.LEVELS.index(floor) :]),
    }


@router.get("/drafts")
def drafts(conn: Conn, _: Nurse) -> list[dict[str, Any]]:
    out = []
    for r in conn.execute(_DRAFTS).fetchall():
        floor = r[10] if r[10] in flow.LEVELS else "emergency"
        out.append(
            {
                "id": str(r[0]),
                **served(r[1], r[2].split(";"), floor),
                "created_at": r[3].isoformat(),
                "patient": {"id": str(r[5]), "name": r[6], "mrn": r[7]} if r[5] else None,
                "conversation_id": str(r[8]) if r[8] else None,
                "open_escalations": list(r[9] or []),
                **_intake(conn, r[8], r[0]),
            }
        )
    return out


class ConfirmIn(BaseModel):
    urgency: Literal["routine", "soon", "urgent", "emergency"]
    reason: str | None = Field(default=None, max_length=500)


@router.post("/{triage_id}/confirm")
def confirm(triage_id: uuid.UUID, body: ConfirmIn, conn: Conn, user: Nurse) -> dict[str, Any]:
    reason, raised = body.reason, False
    try:
        with conn.transaction():
            row = conn.execute(
                "SELECT urgency, state, clinic.triage_floor(intake_ref, patient_id) "
                "FROM clinic.triage_results WHERE id = %s",
                (triage_id,),
            ).fetchone()
            if row is not None and row[1] == "draft" and not (reason or "").strip():
                # Confirming the SERVED proposal (raised to the current floor): the change path
                # with an automatic reason. Only exactly the floor level qualifies; any other
                # change still needs the nurse's own reason, and Postgres re-checks the floor.
                level, _ = flow.raise_to_floor(row[0], [], row[2])
                if body.urgency == level != row[0]:
                    reason, raised = floor_reason(row[2]), True
            new_id = conn.execute(
                "SELECT clinic.confirm_triage(%s, %s, %s, %s)",
                (triage_id, body.urgency, user.token, reason),
            ).fetchone()[0]
    except psycopg.errors.NoDataFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found") from None
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden") from None
    except psycopg.errors.CheckViolation as exc:
        code = (
            "below_escalation_floor"
            if "H02-C2" in str(exc)
            else ("reason_required" if "reason" in str(exc) else "not_draft")
        )
        raise HTTPException(status.HTTP_409_CONFLICT, code) from None
    log_event("triage.confirmed", triage_id=str(new_id), raised_to_floor=raised)
    return {
        "id": str(new_id),
        "urgency": body.urgency,
        "changed": str(new_id) != str(triage_id),
        "raised_to_floor": raised,
    }
