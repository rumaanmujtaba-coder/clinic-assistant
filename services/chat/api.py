"""HTTP API of the patient AI chat and the front-desk live conversations (ADR 0023).

Patient (no login; a conversation token in `X-Chat-Token`, only its hash is stored):
- `POST /chat/conversations` -> token + the welcome template;
- `GET /chat/conversations/current` -> transcript, mode;
- `POST /chat/conversations/current/messages` -> one turn (engine);
- `POST /chat/conversations/current/verified` (+ `X-Patient-Session`) -> binds the chat to the
  verified patient, once (never to another patient);
- `POST /chat/conversations/current/book` (+ `X-Patient-Session`) -> books a slot shown in the
  chat through the scheduling engine; the confirmation is the gated PHI template;
- `GET /chat/status` -> whether the AI assistant is available (degraded mode banner).

Front desk (role front_desk; admin may read):
- `GET /frontdesk/conversations` -> live conversations, escalations first (by severity), then
  hand-off requests, then the rest by last activity;
- `GET /frontdesk/conversations/{id}` -> transcript, escalations (+ actions taken), mode;
- `POST .../takeover` / `.../handback` -> audited mode events; the gate refuses AI sends while
  a human holds the chat; `chat.staff_joined` / `chat.ai_resumed` are sent around the switch;
- `POST .../messages` -> staff text, only in human mode, only after the staff-message checks
  (deterministic + widened checks + guard B; ADR 0022) pass; otherwise not sent, with the reason.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from services.api.log import log_event
from services.chat.engine import (
    ChatEngine,
    ChatModels,
    Conversation,
    create_conversation,
    load_conversation,
    messages,
)
from services.chat.models import ChatModelProvider
from services.frontdesk import identity_web
from services.frontdesk.api import Conn, FrontDesk, FrontDeskRead
from services.frontdesk.scheduling import Actor, Scheduler, SchedulingError
from services.safety.pg import PgAuditSink, PgSystemData
from services.safety.ports import AuditEntry
from services.safety.provenance import ProvenanceError, appointment_slots
from services.staff_messages.api import StaffGuard, _audit_details
from services.staff_messages.guard import check_staff_text

patient = APIRouter(prefix="/chat", tags=["chat"])
staff = APIRouter(prefix="/frontdesk", tags=["frontdesk"])


def get_models(request: Request) -> ChatModels | None:
    p = getattr(request.app.state, "chat_model_provider", None)
    if p is None:
        return None
    try:
        return p.get() if isinstance(p, ChatModelProvider) else p()
    except Exception:  # noqa: BLE001 - no models: every check fails safe
        return None


Models = Annotated[ChatModels | None, Depends(get_models)]


def _conversation(conn: Conn, x_chat_token: Annotated[str | None, Header()] = None) -> Conversation:
    conv = load_conversation(conn, token=x_chat_token) if x_chat_token else None
    if conv is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "chat_token_required")
    return conv


Conv = Annotated[Conversation, Depends(_conversation)]


def _verified(conn, x_patient_session: str | None) -> tuple[uuid.UUID, str] | None:  # noqa: ANN001
    return identity_web.session_patient(conn, x_patient_session) if x_patient_session else None


def _view(conn, conv: Conversation) -> dict[str, Any]:  # noqa: ANN001
    conv = load_conversation(conn, conversation_id=conv.id) or conv
    return {
        "id": str(conv.id),
        "mode": conv.mode,
        "verified": conv.patient_id is not None,
        "language": conv.language,
        "messages": messages(conn, conv.id),
    }


class StartIn(BaseModel):
    language: Literal["en", "ur"] = "en"


@patient.get("/status")
def chat_status(models: Models) -> dict[str, str]:
    return {"assistant": "available" if models is not None else "limited"}


@patient.post("/conversations")
def start(body: StartIn, conn: Conn, models: Models) -> dict[str, Any]:
    conv, token = create_conversation(conn, body.language)
    ChatEngine(conn, conv, models).welcome()
    log_event("chat.started", conversation_id=str(conv.id))
    return {"token": token, **_view(conn, conv)}


@patient.get("/conversations/current")
def current(conn: Conn, conv: Conv) -> dict[str, Any]:
    return _view(conn, conv)


class TurnIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@patient.post("/conversations/current/messages")
def turn(
    body: TurnIn,
    conn: Conn,
    conv: Conv,
    models: Models,
    x_patient_session: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    ver = _verified(conn, x_patient_session)
    engine = ChatEngine(conn, conv, models, verified_patient_id=ver[0] if ver else None)
    res = engine.turn(body.text)
    log_event("chat.turn", conversation_id=str(conv.id), action_code=res.action)
    return {"new_messages": res.messages, "ui": res.ui, "action": res.action,
            **_view(conn, conv)}  # fmt: skip


def _bind(conn, conv: Conversation, x_patient_session: str | None) -> uuid.UUID:  # noqa: ANN001
    ver = _verified(conn, x_patient_session)
    if ver is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "verification_required")
    pid = ver[0]
    if conv.patient_id is not None and conv.patient_id != pid:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "chat_bound_to_another_patient")
    if conv.patient_id is None:
        with conn.transaction():
            conn.execute(
                "UPDATE clinic.chat_conversations SET patient_id = %s WHERE id = %s "
                "AND patient_id IS NULL",
                (pid, conv.id),
            )
            PgAuditSink(conn).write(
                AuditEntry(
                    "system",
                    "chat.patient_session",
                    "chat.patient_bound",
                    "chat_conversation",
                    str(conv.id),
                    pid,
                )  # fmt: skip
            )
        conv.patient_id = pid
    return pid


@patient.post("/conversations/current/verified")
def verified(
    conn: Conn, conv: Conv, x_patient_session: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    _bind(conn, conv, x_patient_session)
    return _view(conn, conv)


class BookIn(BaseModel):
    slot_id: uuid.UUID


@patient.post("/conversations/current/book")
def book(
    body: BookIn,
    conn: Conn,
    conv: Conv,
    models: Models,
    x_patient_session: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    pid = _bind(conn, conv, x_patient_session)
    ver = _verified(conn, x_patient_session)
    engine = ChatEngine(conn, conv, models, verified_patient_id=pid)
    before = max([m["id"] for m in messages(conn, conv.id)] or [0])
    try:
        appt, _c = Scheduler(conn, outbound=engine.out).book(
            pid, body.slot_id, via="chat", actor=Actor("patient_session", ver[1], pid)
        )
    except SchedulingError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, exc.code) from None
    try:
        slots = appointment_slots(PgSystemData(conn), appt, pid)
        if not engine.send("booking.appointment_confirmed", conv.language, slots).allowed:
            engine.handoff(conv.language, "chat.confirmation_blocked")
    except ProvenanceError:
        engine.handoff(conv.language, "chat.confirmation_unavailable")
    return {"appointment_id": str(appt), "new_messages": messages(conn, conv.id, before),
            **_view(conn, conv)}  # fmt: skip


# -- front desk ---------------------------------------------------------------------------------
_SEV = {"emergency": 0, "urgent": 1, "review": 2}

_LIST_SQL = """
SELECT c.id, c.created_at, m.mode, c.patient_id, c.channel,
       pa.given_name || ' ' || pa.family_name, pa.mrn,
       (SELECT max(x.created_at) FROM clinic.chat_messages x WHERE x.conversation_id = c.id),
       (SELECT array_agg(e.severity) FROM clinic.escalation_status e
         WHERE e.conversation_ref = c.ref AND e.is_open),
       EXISTS (SELECT 1 FROM clinic.staff_alerts a
                WHERE a.session_ref_sha256 = encode(sha256(convert_to(c.ref, 'UTF8')), 'hex')
                  AND a.kind IN ('chat_human_requested', 'chat_ai_unavailable',
                                 'chat_clinical_question', 'inbound_blocked',
                                 'voice_staff_requested', 'voice_callback_request',
                                 'voice_consent_declined', 'voice_turn_timeout',
                                 'voice_staff_unavailable')),
       -- ADR 0030 §5: still waiting for a person (asked since the last mode change; call live)
       (m.mode = 'ai' AND EXISTS (SELECT 1 FROM clinic.staff_alerts a
                WHERE a.session_ref_sha256 = encode(sha256(convert_to(c.ref, 'UTF8')), 'hex')
                  AND a.kind IN ('chat_human_requested', 'voice_staff_requested',
                                 'voice_turn_timeout')
                  AND a.created_at > COALESCE((SELECT max(x.created_at)
                        FROM clinic.chat_mode_events x WHERE x.conversation_id = c.id),
                        '-infinity'::timestamptz))
        AND NOT EXISTS (SELECT 1 FROM clinic.voice_call_events v
                         WHERE v.conversation_id = c.id AND v.kind = 'call_ended')),
       (SELECT t.urgency FROM clinic.triage_results t
         WHERE t.intake_ref = c.ref AND t.state IN ('approved', 'draft')
         ORDER BY (t.state = 'approved') DESC, t.created_at DESC LIMIT 1),
       (SELECT t.state = 'approved' FROM clinic.triage_results t
         WHERE t.intake_ref = c.ref AND t.state IN ('approved', 'draft')
         ORDER BY (t.state = 'approved') DESC, t.created_at DESC LIMIT 1)
  FROM clinic.chat_conversations c
  JOIN clinic.chat_conversation_mode m ON m.id = c.id
  LEFT JOIN clinic.patients pa ON pa.id = c.patient_id
 WHERE c.created_at > now() - interval '24 hours'
"""


@staff.get("/conversations")
def conversations(conn: Conn, _: FrontDeskRead) -> list[dict[str, Any]]:
    out = []
    for r in conn.execute(_LIST_SQL).fetchall():
        sev = sorted(r[8] or [], key=lambda s: _SEV.get(s, 9))
        urgency = sev[0] if sev else ("review" if r[9] else "none")
        out.append(
            {
                "id": str(r[0]),
                "created_at": r[1].isoformat(),
                "mode": r[2],
                "channel": r[4],
                "patient_id": str(r[3]) if r[3] else None,
                "patient_name": r[5],
                "mrn": r[6],
                "last_activity": (r[7] or r[1]).isoformat(),
                "urgency": urgency,
                "escalated": bool(sev),
                "needs_staff": bool(r[9]),
                # Phase 8: the nurse-confirmed triage level, else the proposed draft (staff only)
                "triage": r[11],
                "triage_confirmed": bool(r[12]),
                "waiting_staff": bool(r[10]),
            }
        )
    # Escalations stay pinned on top by severity (H17-C3); then by triage level (confirmed, else
    # proposed; Phase 8 item 3) instead of arrival order; then the latest activity.
    rank = {"emergency": 0, "urgent": 1, "review": 2, "none": 3}
    trank = {"emergency": 0, "urgent": 1, "soon": 2, "routine": 3, None: 4}
    out.sort(key=lambda c: c["last_activity"], reverse=True)
    out.sort(key=lambda c: (not c["escalated"], not c["waiting_staff"], rank[c["urgency"]],
                            trank[c["triage"]]))  # fmt: skip
    return out


def _staff_conv(conn, conversation_id: uuid.UUID) -> Conversation:  # noqa: ANN001
    conv = load_conversation(conn, conversation_id=conversation_id)
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return conv


@staff.get("/conversations/{conversation_id}")
def conversation(conversation_id: uuid.UUID, conn: Conn, _: FrontDeskRead) -> dict[str, Any]:
    conv = _staff_conv(conn, conversation_id)
    esc = conn.execute(
        "SELECT e.id, e.severity, e.reason_codes, e.source, e.raised_at, e.is_open, "
        "COALESCE((SELECT array_agg(a.action ORDER BY a.created_at) FROM clinic.alert_actions a "
        "WHERE a.escalation_id = e.id), '{}') FROM clinic.escalation_status e "
        "WHERE e.conversation_ref = %s ORDER BY e.raised_at",
        (conv.ref,),
    ).fetchall()
    who = None
    if conv.patient_id:
        p = conn.execute(
            "SELECT given_name || ' ' || family_name, mrn FROM clinic.patients WHERE id = %s",
            (conv.patient_id,),
        ).fetchone()
        who = {"id": str(conv.patient_id), "name": p[0], "mrn": p[1]}
    return {
        "id": str(conv.id),
        "mode": conv.mode,
        "channel": conv.channel,
        "language": conv.language,
        "patient": who,
        "escalations": [
            {
                "id": str(e[0]),
                "severity": e[1],
                "reason_codes": list(e[2]),
                "source": e[3],
                "raised_at": e[4].isoformat(),
                "open": e[5],
                "actions": list(e[6]),
            }  # fmt: skip
            for e in esc
        ],
        "messages": messages(conn, conv.id, staff=True),
    }


def _mode(conn, conv: Conversation, mode: str, user_id: uuid.UUID) -> None:  # noqa: ANN001
    with conn.transaction():
        conn.execute(
            "INSERT INTO clinic.chat_mode_events (conversation_id, mode, actor_id) "
            "VALUES (%s, %s, %s)",
            (conv.id, mode, user_id),
        )
        PgAuditSink(conn).write(
            AuditEntry(
                "user",
                str(user_id),
                f"chat.{'takeover' if mode == 'human' else 'handback'}",
                "chat_conversation",
                str(conv.id),
                conv.patient_id,
            )  # fmt: skip
        )
    conv.mode = mode


def _engine(conn, conv: Conversation) -> ChatEngine:  # noqa: ANN001
    """A call's notices go out on the voice channel (spoken by clinic-voice, ADR 0026)."""
    if conv.channel == "voice":
        from services.voice.brain import VoiceBrain  # noqa: PLC0415

        return VoiceBrain(conn, conv, None)
    return ChatEngine(conn, conv, None)


def _emergency_open(conn, conv: Conversation) -> bool:  # noqa: ANN001
    return bool(
        conn.execute(
            "SELECT EXISTS (SELECT 1 FROM clinic.escalation_status WHERE conversation_ref = %s "
            "AND is_open AND severity = 'emergency')",
            (conv.ref,),
        ).fetchone()[0]
    )


@staff.post("/conversations/{conversation_id}/takeover")
def takeover(conversation_id: uuid.UUID, conn: Conn, user: FrontDesk) -> dict[str, Any]:
    conv = _staff_conv(conn, conversation_id)
    if conv.mode != "human":
        # The notice goes out while the AI still holds the chat; then the gate refuses AI sends.
        _engine(conn, conv).send("chat.staff_joined", conv.language)
        _mode(conn, conv, "human", user.id)
    return conversation(conversation_id, conn, user)


@staff.post("/conversations/{conversation_id}/handback")
def handback(conversation_id: uuid.UUID, conn: Conn, user: FrontDesk) -> dict[str, Any]:
    conv = _staff_conv(conn, conversation_id)
    if conv.mode == "human" and _emergency_open(conn, conv):
        # A conversation with an open emergency stays with staff: calls (Phase 7 item 8, ADR 0026
        # §8) and, since owner item D-b, chats too. No automated component takes it back while
        # the escalation is open (rule 2); a clinician's resolution lifts the block.
        PgAuditSink(conn).write(
            AuditEntry(
                "user",
                str(user.id),
                "voice.handback_blocked" if conv.channel == "voice" else "chat.handback_blocked",
                "chat_conversation",
                str(conv.id),
                conv.patient_id,
                {"reason": "emergency_open"},
            )  # fmt: skip
        )
        raise HTTPException(status.HTTP_409_CONFLICT, "emergency_open")
    if conv.mode == "human":
        _mode(conn, conv, "ai", user.id)
        _engine(conn, conv).send("chat.ai_resumed", conv.language)
    return conversation(conversation_id, conn, user)


class StaffChatIn(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


@staff.post("/conversations/{conversation_id}/messages")
def staff_message(
    conversation_id: uuid.UUID, body: StaffChatIn, conn: Conn, user: FrontDesk, guard: StaffGuard
) -> dict[str, Any]:
    conv = _staff_conv(conn, conversation_id)
    if conv.mode != "human":
        raise HTTPException(status.HTTP_409_CONFLICT, "take_over_first")
    if conv.channel == "voice" and re.search(r"[\u0600-\u06FF]", body.body):
        # Spoken by TTS: Urdu needs the Devanagari TTS form, which staff text does not have.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "voice_english_only")
    chk = check_staff_text(body.body, guard)
    with conn.transaction():
        mid = None
        if chk.result == "pass":
            mid = conn.execute(
                "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, author_id) "
                "VALUES (%s, 'staff', %s, %s) RETURNING id",
                (conv.id, body.body, user.id),
            ).fetchone()[0]
        audit = PgAuditSink(conn)
        audit.write(
            AuditEntry(
                "user",
                str(user.id),
                "chat.staff_message.gate",
                "chat_conversation",
                str(conv.id),
                conv.patient_id,
                {**_audit_details(chk, len(body.body)), "chat_message_id": mid},
            )  # fmt: skip
        )
        if chk.verdict is not None:
            v = chk.verdict
            audit.write(
                AuditEntry(
                    "ai",
                    "safety.outbound_guard_b",
                    "chat.staff_message.guard_b",
                    "chat_conversation",
                    str(conv.id),
                    conv.patient_id,
                    {"label": v.label, "call_id": v.call_id},
                    model_id=v.model_id or "unknown",
                    prompt_version=v.prompt_version,
                    source_links=(f"{conv.ref}:staff_message",),
                )  # fmt: skip
            )
    reason = None
    if chk.block_kind == "clinical":
        reason = "Clinical advice must come from a clinician — please phone the patient"
    elif chk.block_kind == "unavailable":
        reason = (
            "The safety check is unavailable, so the message was not sent. "
            "Please phone the patient."
        )
    return {
        "status": "sent" if chk.result == "pass" else "blocked",
        "reason_code": chk.reason_code,
        "block_kind": chk.block_kind,
        "reason": reason,
        **conversation(conversation_id, conn, user),
    }
