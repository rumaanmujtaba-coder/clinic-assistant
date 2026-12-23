"""Escalation queue and clinician resolution (CLAUDE.md rule 2).

Resolution goes through clinic.resolve_escalation(), which re-checks inside the database that
the session belongs to an active clinician and writes a new row; the escalation never changes.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from psycopg import errors as pg_errors
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from services.api.auth import CurrentUser, require_roles
from services.api.db import get_session
from services.api.log import log_event

router = APIRouter(prefix="/escalations", tags=["escalations"])


class EscalationOut(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID | None
    channel: str
    source: str
    severity: str
    reason_codes: list[str]
    raised_at: datetime
    is_open: bool


class ResolveIn(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class ResolveOut(BaseModel):
    resolution_id: uuid.UUID


@router.get("/open", response_model=list[EscalationOut])
async def open_escalations(
    _: Annotated[CurrentUser, Depends(require_roles("front_desk", "nurse", "clinician"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[EscalationOut]:
    rows = await session.execute(
        text(
            "SELECT id, patient_id, channel, source, severity, reason_codes, raised_at, is_open "
            "FROM escalation_status WHERE is_open "
            "ORDER BY array_position(ARRAY['emergency', 'urgent', 'review'], severity), raised_at"
        )
    )
    return [EscalationOut(**r._mapping) for r in rows]


@router.post("/{escalation_id}/resolve", response_model=ResolveOut)
async def resolve(
    escalation_id: uuid.UUID,
    body: ResolveIn,
    user: Annotated[CurrentUser, Depends(require_roles("clinician"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ResolveOut:
    try:
        resolution_id = (
            await session.execute(
                text("SELECT resolve_escalation(:eid, :tok, :reason)"),
                {"eid": escalation_id, "tok": user.token, "reason": body.reason},
            )
        ).scalar_one()
        await session.commit()
    except DBAPIError as exc:
        await session.rollback()
        orig = exc.orig
        if isinstance(orig, pg_errors.UniqueViolation):
            raise HTTPException(status.HTTP_409_CONFLICT, "already resolved") from None
        if isinstance(orig, pg_errors.NoDataFound):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found") from None
        if isinstance(orig, pg_errors.InsufficientPrivilege):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden") from None
        raise
    log_event("escalation.resolved", escalation_id=escalation_id, user_id=user.id)
    return ResolveOut(resolution_id=resolution_id)


# -- clinician Escalations page (owner items E-y / E-z, 2026-12-22) ------------------------------
# Every OPEN escalation, including unverified conversations (patient_id NULL) and voice calls:
# emergencies first, then urgent, then review, then NEWEST first (owner item A-6, 2026-12-23).
# Each row carries its conversation, the latest named assignee (append-only
# alert_actions.assignee_id, migration 0019; A-4: else "any clinician"), the latest triage
# result of the same conversation (confirmed first, else the draft) and
# the triage floor computed by clinic.triage_floor() from OPEN escalations only, so resolving one
# escalation lowers the floor only by that escalation. Closing uses POST /{id}/resolve above
# (clinic.resolve_escalation(): clinician only, a new row + an audit entry; the escalation row is
# never changed). Reading and assigning are clinician + nurse (A-12: a nurse names a clinician,
# never "assign to me"); closing is clinician-only; the clinician list for the pickers is front
# desk + nurse + clinician. Every assignment and every
# transcript view is audited.
from datetime import date, time, timedelta  # noqa: E402

import psycopg  # noqa: E402
from fastapi import Query  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from services.chat.engine import messages as _transcript  # noqa: E402
from services.frontdesk.api import get_conn  # noqa: E402
from services.safety.provenance import CLINIC_TZ  # noqa: E402

SyncConn = Annotated[psycopg.Connection, Depends(get_conn)]
Clinician = Annotated[CurrentUser, Depends(require_roles("clinician"))]
# A-12 (owner 2026-12-23): nurses VIEW escalations and assign them to a clinician; only a
# clinician closes (POST /{id}/resolve above, and clinic.resolve_escalation() in the database).
ClinicalStaff = Annotated[CurrentUser, Depends(require_roles("clinician", "nurse"))]

_SEVERITY_ORDER = "array_position(ARRAY['emergency', 'urgent', 'review'], e.severity)"
_ASSIGNEE = (
    "(SELECT a.assignee_id FROM clinic.alert_actions a WHERE a.escalation_id = e.id "
    "AND a.assignee_id IS NOT NULL ORDER BY a.created_at DESC, a.id LIMIT 1)"
)
# Owner item A-4 (2026-12-23): an 'assign_clinician' action WITHOUT a named clinician is the
# front desk's "Any clinician"; it is shown as such while no clinician has been named.
_ANY_CLINICIAN = (
    "EXISTS (SELECT 1 FROM clinic.alert_actions a WHERE a.escalation_id = e.id "
    "AND a.action = 'assign_clinician')"
)
_TRIAGE = (
    "(SELECT jsonb_build_object('id', t.id, 'urgency', t.urgency, 'state', t.state, "
    "'created_at', t.created_at) FROM clinic.triage_results t "
    "WHERE t.state IN ('approved', 'draft') AND (t.intake_ref = e.conversation_ref "
    "OR (e.conversation_ref IS NULL AND t.patient_id = e.patient_id)) "
    "ORDER BY (t.state = 'approved') DESC, t.created_at DESC LIMIT 1)"
)
_LIST_SQL = f"""
SELECT e.id, e.severity, e.reason_codes, e.source, e.channel, e.raised_at,
       COALESCE(e.patient_id, c.patient_id), pa.given_name || ' ' || pa.family_name, pa.mrn,
       e.conversation_ref, c.id, c.channel, x.assignee_id, u.display_name, {_TRIAGE},
       clinic.triage_floor(e.conversation_ref, COALESCE(e.patient_id, c.patient_id)),
       {_ANY_CLINICIAN}
  FROM clinic.escalation_status e
  LEFT JOIN clinic.chat_conversations c ON c.ref = e.conversation_ref
  LEFT JOIN clinic.patients pa ON pa.id = COALESCE(e.patient_id, c.patient_id)
  LEFT JOIN LATERAL (SELECT {_ASSIGNEE} AS assignee_id) x ON true
  LEFT JOIN clinic.users u ON u.id = x.assignee_id
 WHERE e.is_open
"""  # noqa: S608 - constant SQL fragments; values are bound


_VIEW_SQL = f"""
SELECT e.id, e.severity, e.reason_codes, e.source, e.channel, e.raised_at,
       COALESCE(e.patient_id, c.patient_id), pa.given_name || ' ' || pa.family_name, pa.mrn,
       e.conversation_ref, c.id, c.channel, x.assignee_id, u.display_name, {_TRIAGE},
       clinic.triage_floor(e.conversation_ref, COALESCE(e.patient_id, c.patient_id)),
       {_ANY_CLINICIAN}, e.is_open, e.resolved_at,
       (SELECT r.reason FROM clinic.escalation_resolutions r WHERE r.escalation_id = e.id),
       (SELECT ru.display_name FROM clinic.users ru WHERE ru.id = e.resolved_by), c.language
  FROM clinic.escalation_status e
  LEFT JOIN clinic.chat_conversations c ON c.ref = e.conversation_ref
  LEFT JOIN clinic.patients pa ON pa.id = COALESCE(e.patient_id, c.patient_id)
  LEFT JOIN LATERAL (SELECT {_ASSIGNEE} AS assignee_id) x ON true
  LEFT JOIN clinic.users u ON u.id = x.assignee_id
 WHERE e.id = %s
"""  # noqa: S608 - constant SQL fragments; values are bound


def _row(r: tuple, me: uuid.UUID) -> dict:
    return {
        "id": r[0],
        "severity": r[1],
        "reason_codes": list(r[2]),
        "source": r[3],
        "channel": r[4],
        "raised_at": r[5],
        "patient": {"id": r[6], "name": r[7], "mrn": r[8]} if r[6] else None,
        "conversation_ref": r[9],
        "conversation_id": r[10],
        "conversation_channel": r[11],
        "assignee": {"id": r[12], "name": r[13]} if r[12] else None,
        "assigned_to_me": r[12] == me,
        "triage": r[14],
        "floor": r[15],
        # A-4: assigned with "Any clinician" (no clinician named yet)
        "any_clinician": bool(r[16]) and r[12] is None,
    }


_CHANNELS = ("chat", "voice", "web", "sms", "phone", "staff")


@router.get("/clinician")
def clinician_escalations(
    conn: SyncConn,
    user: ClinicalStaff,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    channel: Annotated[str | None, Query(max_length=10)] = None,
    verified: Annotated[bool | None, Query()] = None,
    assigned: Annotated[str | None, Query(max_length=40)] = None,
) -> list[dict]:
    """Open escalations, most severe first, then NEWEST first (owner item A-6, 2026-12-23).

    Filters (all optional, combined with AND): `date_from` / `date_to` (inclusive, clinic local
    date of raised_at), `channel` (the conversation's channel, else the escalation's), `verified`
    (a patient is linked or not), `assigned` ("me", "unassigned" = no clinician named, or a
    clinician's user id)."""
    where: list[str] = []
    args: list[object] = []
    if date_from is not None:
        where.append("e.raised_at >= %s")
        args.append(datetime.combine(date_from, time(0, 0), CLINIC_TZ))
    if date_to is not None:
        where.append("e.raised_at < %s")
        args.append(datetime.combine(date_to + timedelta(days=1), time(0, 0), CLINIC_TZ))
    if channel is not None:
        if channel not in _CHANNELS:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_channel")
        where.append("COALESCE(c.channel, e.channel) = %s")
        args.append(channel)
    if verified is not None:
        where.append(
            "COALESCE(e.patient_id, c.patient_id) IS " + ("NOT NULL" if verified else "NULL")
        )
    if assigned is not None:
        if assigned == "me":
            where.append("x.assignee_id = %s")
            args.append(user.id)
        elif assigned == "unassigned":
            where.append("x.assignee_id IS NULL")
        else:
            try:
                who = uuid.UUID(assigned)
            except ValueError:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_assigned"
                ) from None
            where.append("x.assignee_id = %s")
            args.append(who)
    sql = _LIST_SQL + "".join(f" AND {w}" for w in where)
    sql += f" ORDER BY {_SEVERITY_ORDER}, e.raised_at DESC, e.id"
    rows = conn.execute(sql, args).fetchall()
    return [_row(r, user.id) for r in rows]


@router.get("/assigned/count")
def assigned_count(conn: SyncConn, user: Clinician) -> dict[str, int]:
    """The nav badge: open escalations whose latest named assignee is the signed-in clinician."""
    n = conn.execute(
        f"SELECT count(*) FROM clinic.escalation_status e WHERE e.is_open AND {_ASSIGNEE} = %s",  # noqa: S608
        (user.id,),
    ).fetchone()[0]
    return {"count": n}


@router.get("/clinicians")
def clinicians(
    conn: SyncConn,
    _: Annotated[CurrentUser, Depends(require_roles("front_desk", "nurse", "clinician"))],
) -> list[dict]:
    rows = conn.execute(
        "SELECT id, display_name FROM clinic.users WHERE role = 'clinician' AND is_active "
        "ORDER BY display_name, id"
    ).fetchall()
    return [{"id": r[0], "name": r[1]} for r in rows]


class AssignIn(BaseModel):
    # None = "assign to me"
    assignee_id: uuid.UUID | None = None


def record_assignment(
    conn: psycopg.Connection, escalation_id: uuid.UUID, actor: CurrentUser,
    assignee_id: uuid.UUID | None,
) -> uuid.UUID:  # fmt: skip
    """Append an 'assign_clinician' alert action naming `assignee_id` (may be None: "a clinician
    is needed") and audit it. Raises 404 / 422. The escalation itself is never changed."""
    with conn.transaction():
        row = conn.execute(
            "SELECT patient_id FROM clinic.escalations WHERE id = %s", (escalation_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
        try:
            with conn.transaction():
                aid = conn.execute(
                    "INSERT INTO clinic.alert_actions (escalation_id, action, actor_id, "
                    "assignee_id) VALUES (%s, 'assign_clinician', %s, %s) RETURNING id",
                    (escalation_id, actor.id, assignee_id),
                ).fetchone()[0]
        except (pg_errors.CheckViolation, pg_errors.ForeignKeyViolation):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "not_a_clinician") from None
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "patient_id, details) VALUES ('user', %s, 'escalation.alert_action', 'escalation', "
            "%s, %s, %s)",
            (str(actor.id), str(escalation_id), row[0],
             Jsonb({"action": "assign_clinician", "alert_action_id": str(aid),
                    "assignee_id": str(assignee_id) if assignee_id else None,
                    "role": actor.role})),
        )  # fmt: skip
    return aid


@router.post("/{escalation_id}/assign")
def assign(escalation_id: uuid.UUID, body: AssignIn, conn: SyncConn, user: ClinicalStaff) -> dict:
    """A clinician takes an escalation ("assign to me") or names another clinician. A nurse
    (A-12) names a clinician; "assign to me" is refused (422 `assignee_required`)."""
    if user.role == "nurse" and body.assignee_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "assignee_required")
    is_open = conn.execute(
        "SELECT is_open FROM clinic.escalation_status WHERE id = %s", (escalation_id,)
    ).fetchone()
    if is_open is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    if not is_open[0]:
        raise HTTPException(status.HTTP_409_CONFLICT, "not_open")
    assignee = body.assignee_id or user.id
    record_assignment(conn, escalation_id, user, assignee)
    log_event("escalation.assigned", escalation_id=escalation_id, user_id=user.id)
    return {"escalation_id": escalation_id, "assignee_id": assignee}


@router.get("/{escalation_id}/view")
def escalation_view(escalation_id: uuid.UUID, conn: SyncConn, user: ClinicalStaff) -> dict:
    """One escalation with its conversation / call transcript (staff view), the other
    escalations of the same conversation, its triage results and the current floor."""
    e = conn.execute(
        _VIEW_SQL,
        (escalation_id,),
    ).fetchone()
    if e is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    out = _row(e[:17], user.id)
    out.update(is_open=e[17], resolved_at=e[18], resolution_reason=e[19], resolved_by=e[20],
               language=e[21])  # fmt: skip
    related = []
    if e[9]:
        related = [
            {
                "id": r[0],
                "severity": r[1],
                "reason_codes": list(r[2]),
                "raised_at": r[3],
                "is_open": r[4],
            }  # fmt: skip
            for r in conn.execute(
                "SELECT id, severity, reason_codes, raised_at, is_open FROM "
                "clinic.escalation_status WHERE conversation_ref = %s ORDER BY raised_at",
                (e[9],),
            ).fetchall()
        ]
    out["conversation_escalations"] = related
    triage = conn.execute(
        "SELECT t.id, t.urgency, t.state, t.origin, t.created_at, t.rationale FROM "
        "clinic.triage_results t WHERE t.intake_ref = %s OR (%s::text IS NULL AND "
        "t.patient_id = %s) ORDER BY t.created_at DESC LIMIT 20",
        (e[9], e[9], e[6]),
    ).fetchall()
    out["triage_results"] = [
        {
            "id": r[0],
            "urgency": r[1],
            "state": r[2],
            "origin": r[3],
            "created_at": r[4],
            "rationale": [x for x in (r[5] or "").split(";") if x],
        }  # fmt: skip
        for r in triage
    ]
    out["messages"] = _transcript(conn, e[10], staff=True) if e[10] else []
    with conn.transaction():
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "patient_id, details) VALUES ('user', %s, 'escalation.viewed', 'escalation', %s, %s, "
            "%s)",
            (str(user.id), str(escalation_id), e[6], Jsonb({"role": user.role})),
        )
    return out
