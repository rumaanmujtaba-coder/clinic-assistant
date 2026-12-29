"""HTTP API of the patient AI chat and the front-desk live conversations (ADR 0023).

Patient (no login; a conversation token in `X-Chat-Token`, only its hash is stored):
- `POST /chat/conversations` -> token + the welcome template;
- `GET /chat/conversations/current` -> transcript, mode;
- `POST /chat/conversations/current/messages` -> one turn (engine);
- `POST /chat/conversations/current/verified` (+ `X-Patient-Session`) -> binds the chat to the
  verified patient, once (never to another patient);
- `POST /chat/conversations/current/book` (+ `X-Patient-Session`) -> books a slot shown in the
  chat through the scheduling engine (or, with `reschedule_of`, moves the verified patient's own
  appointment to it, U-1); the confirmation is the gated PHI template;
- `GET /chat/status` -> whether the AI assistant is available (degraded mode banner);
- `POST /chat/conversations/current/end` -> the patient ends the chat (A-10, ADR 0035): one
  append-only `chat_end_events` row + audit; staff then see it Ended. Escalations are never
  touched (rule 2) and a later patient message is still handled (the patient path is never
  gated); the page offers "Start a new chat" (a new conversation).

Front desk (role front_desk; admin may read):
- `GET /frontdesk/conversations` -> every chat and call active in the last 24 h (by LAST
  ACTIVITY, verified or not; L-1, ADR 0040: older ones with an open escalation are on the
  Escalations page): active before ended, then escalations first (by severity), then hand-off
  requests, then triage level, then the newest activity first (owner item A-2); each carries
  `ended` (A-3: a call after hang-up; a chat idle for CLINIC_CHAT_IDLE_END_MINUTES);
- `GET /frontdesk/conversations/{id}` -> transcript, escalations (+ actions taken), mode;
- `POST .../takeover` / `.../handback` -> audited mode events; the gate refuses AI sends while
  a human holds the chat; `chat.staff_joined` / `chat.ai_resumed` are sent around the switch;
- `POST .../messages` -> staff text, only in human mode, only after the staff-message checks
  (deterministic + widened checks + guard B; ADR 0022) pass; otherwise not sent, with the reason.
- Ended conversations (A-3): take-over and every staff send are refused (409
  `conversation_ended`, audited `chat.staff_action_refused_ended`); the console offers
  "Call patient" and `POST .../callback` (adds the conversation to the ADR 0030 callback queue,
  append-only staff alert `frontdesk_callback`, audited). Patient-side and emergency paths are
  never affected: "ended" only gates staff actions.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from services.api.log import log_event
from services.api.settings import get_settings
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
from services.safety.pg import PgAlertSink, PgAuditSink, PgSystemData
from services.safety.ports import Alert, AuditEntry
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
        "ended_by_patient": ended_state(conn, conv) == "patient_ended",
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


@patient.post("/conversations/current/end")
def end(conn: Conn, conv: Conv) -> dict[str, Any]:
    """A-10: the patient ends this chat. Idempotent; nothing is sent and no escalation changes."""
    if conv.channel != "chat":
        raise HTTPException(status.HTTP_409_CONFLICT, "not_a_chat")
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO clinic.chat_end_events (conversation_id, reason) "
            "VALUES (%s, 'patient_ended') ON CONFLICT (conversation_id) DO NOTHING RETURNING id",
            (conv.id,),
        ).fetchone()
        if row is not None:
            PgAuditSink(conn).write(
                AuditEntry(
                    "system",
                    "chat.patient",
                    "chat.patient_ended",
                    "chat_conversation",
                    str(conv.id),
                    conv.patient_id,
                    {"mode": conv.mode},
                )  # fmt: skip
            )
    log_event("chat.patient_ended", conversation_id=str(conv.id))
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
    # U-1 (ADR 0038 §6): change an appointment chosen in the chat; the scheduler checks it is
    # the verified patient's own (another patient's appointment is "not found")
    reschedule_of: uuid.UUID | None = None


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
    ui: dict[str, Any] | None = None
    try:
        sched, actor = Scheduler(conn, outbound=engine.out), Actor("patient_session", ver[1], pid)
        if body.reschedule_of is not None:
            appt, _c = sched.reschedule(body.reschedule_of, body.slot_id, actor=actor, via="chat")
        else:
            appt, _c = sched.book(pid, body.slot_id, via="chat", actor=actor)
    except SchedulingError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, exc.code) from None
    try:
        slots = appointment_slots(PgSystemData(conn), appt, pid)
        if not engine.send("booking.appointment_confirmed", conv.language, slots).allowed:
            engine.handoff(conv.language, "chat.confirmation_blocked")
        else:
            # E-z (owner 2026-12-23): an intake deferred behind the same-day offer starts now
            ui = engine.ask_deferred_intake(conv.language).ui
    except ProvenanceError:
        engine.handoff(conv.language, "chat.confirmation_unavailable")
    return {"appointment_id": str(appt), "new_messages": messages(conn, conv.id, before),
            "ui": ui, **_view(conn, conv)}  # fmt: skip


# -- front desk ---------------------------------------------------------------------------------
_SEV = {"emergency": 0, "urgent": 1, "review": 2}

_LIST_SQL = """
SELECT c.id, c.created_at, m.mode, c.patient_id, c.channel,
       pa.given_name || ' ' || pa.family_name, pa.mrn,
       la.last_at,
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
         ORDER BY (t.state = 'approved') DESC, t.created_at DESC LIMIT 1),
       ce.ended_at,
       (SELECT min(pe.created_at) FROM clinic.chat_end_events pe WHERE pe.conversation_id = c.id)
  FROM clinic.chat_conversations c
  JOIN clinic.chat_conversation_mode m ON m.id = c.id
  LEFT JOIN clinic.patients pa ON pa.id = c.patient_id
  CROSS JOIN LATERAL (SELECT GREATEST(c.created_at, (SELECT max(x.created_at)
                        FROM clinic.chat_messages x WHERE x.conversation_id = c.id)) AS last_at) la
  LEFT JOIN LATERAL (SELECT min(v.created_at) AS ended_at FROM clinic.voice_call_events v
                      WHERE v.conversation_id = c.id AND v.kind = 'call_ended') ce ON true
 -- A-2 (owner, 2026-12-23): the window is on the LAST ACTIVITY, not the creation time. L-1
 -- (owner, 2026-12-24, ADR 0040): it applies to EVERY conversation; an older one with an open
 -- escalation is on the Escalations page (and the Live queue), not here.
 WHERE la.last_at > now() - interval '24 hours'
"""


def idle_end_minutes() -> int:
    """A-3: minutes without a message after which a web chat is shown as ended (config
    `CLINIC_CHAT_IDLE_END_MINUTES`, default 30)."""
    return get_settings().clinic_chat_idle_end_minutes


def _ended_state(
    channel: str,
    last_at: dt.datetime,
    call_ended_at: dt.datetime | None,
    now: dt.datetime,
    patient_ended_at: dt.datetime | None = None,
) -> str | None:
    """A-3: `call_ended` (a call after hang-up; stays ended), `patient_ended` (A-10: the patient
    pressed "End chat" and wrote nothing after it), `idle` (no message for the idle time; a new
    patient message re-activates the conversation) or None (live). Derived from stored events,
    and only ever used to gate STAFF actions."""
    if channel == "voice" and call_ended_at is not None:
        return "call_ended"
    if patient_ended_at is not None and patient_ended_at >= last_at:
        return "patient_ended"
    if now - last_at > dt.timedelta(minutes=idle_end_minutes()):
        return "idle"
    return None


@staff.get("/conversations")
def conversations(conn: Conn, _: FrontDeskRead) -> list[dict[str, Any]]:
    out = []
    now = conn.execute("SELECT now()").fetchone()[0]
    for r in conn.execute(_LIST_SQL).fetchall():
        sev = sorted(r[8] or [], key=lambda s: _SEV.get(s, 9))
        urgency = sev[0] if sev else ("review" if r[9] else "none")
        ended = _ended_state(r[4], r[7], r[13], now, r[14])
        out.append(
            {
                "id": str(r[0]),
                "created_at": r[1].isoformat(),
                "mode": r[2],
                "channel": r[4],
                "patient_id": str(r[3]) if r[3] else None,
                "patient_name": r[5],
                "mrn": r[6],
                "last_activity": r[7].isoformat(),
                "urgency": urgency,
                "escalated": bool(sev),
                "needs_staff": bool(r[9]),
                # Phase 8: the nurse-confirmed triage level, else the proposed draft (staff only)
                "triage": r[11],
                "triage_confirmed": bool(r[12]),
                # nobody is waiting on an ended call / idle chat (A-3)
                "waiting_staff": bool(r[10]) and ended is None,
                "ended": ended is not None,
                "ended_reason": ended,
            }
        )
    # Among the active ones, escalations stay on top by severity (H17-C3); then waiting for a
    # person (ADR 0030 §5); then by triage level (confirmed, else proposed; Phase 8 item 3); then
    # the NEWEST activity first (A-2). The sorts are stable: the last-activity sort runs first.
    rank = {"emergency": 0, "urgent": 1, "review": 2, "none": 3}
    trank = {"emergency": 0, "urgent": 1, "soon": 2, "routine": 3, None: 4}
    out.sort(key=lambda c: c["last_activity"], reverse=True)
    # L-1: active conversations first; ended ones (hidden behind "Show ended") after them.
    out.sort(key=lambda c: (c["ended"], not c["escalated"], rank[c["urgency"]],
                            not c["waiting_staff"], trank[c["triage"]]))  # fmt: skip
    return out


def _staff_conv(conn, conversation_id: uuid.UUID) -> Conversation:  # noqa: ANN001
    conv = load_conversation(conn, conversation_id=conversation_id)
    if conv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return conv


def ended_state(conn, conv: Conversation) -> str | None:  # noqa: ANN001
    """A-3: why staff may no longer act on this conversation (`call_ended` / `idle`), or None."""
    r = conn.execute(
        "SELECT now(), GREATEST(c.created_at, (SELECT max(x.created_at) FROM "
        "clinic.chat_messages x WHERE x.conversation_id = c.id)), (SELECT min(v.created_at) "
        "FROM clinic.voice_call_events v WHERE v.conversation_id = c.id "
        "AND v.kind = 'call_ended'), (SELECT min(pe.created_at) FROM clinic.chat_end_events pe "
        "WHERE pe.conversation_id = c.id) FROM clinic.chat_conversations c WHERE c.id = %s",
        (conv.id,),
    ).fetchone()
    return _ended_state(conv.channel, r[1], r[2], r[0], r[3])


def refuse_if_ended(conn, conv: Conversation, user_id: uuid.UUID, action: str) -> None:  # noqa: ANN001
    """A-3: take-over and staff sends are refused on an ended call / idle chat (409
    `conversation_ended`, audited). Staff actions only: patient and emergency paths never
    pass through here."""
    why = ended_state(conn, conv)
    if why is None:
        return
    PgAuditSink(conn).write(
        AuditEntry(
            "user",
            str(user_id),
            "chat.staff_action_refused_ended",
            "chat_conversation",
            str(conv.id),
            conv.patient_id,
            {"attempted": action, "reason": why, "channel": conv.channel},
        )  # fmt: skip
    )
    raise HTTPException(status.HTTP_409_CONFLICT, "conversation_ended")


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
            "SELECT given_name || ' ' || family_name, mrn, phone FROM clinic.patients "
            "WHERE id = %s",
            (conv.patient_id,),
        ).fetchone()
        # phone: the REGISTERED number of a verified patient ("Call patient", A-3)
        who = {"id": str(conv.patient_id), "name": p[0], "mrn": p[1], "phone": p[2]}
    ended = ended_state(conn, conv)
    return {
        "id": str(conv.id),
        "mode": conv.mode,
        "channel": conv.channel,
        "language": conv.language,
        "patient": who,
        "ended": ended is not None,
        "ended_reason": ended,
        "in_callback_queue": _callback_open(conn, conv),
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
    refuse_if_ended(conn, conv, user.id, "takeover")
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


def voice_staff_urdu_enabled(request: Request) -> bool:
    """K-3 (ADR 0039 §9) is OFF by default (owner decision 2026-12-24: on only after a native
    Urdu speaker has heard converted samples). On: CLINIC_VOICE_STAFF_URDU=1 in deploy/.env (or
    app.state.voice_staff_urdu in tests). The takeover safety test covers both states."""
    flag = getattr(request.app.state, "voice_staff_urdu", None)
    if flag is not None:
        return bool(flag)
    return os.environ.get("CLINIC_VOICE_STAFF_URDU", "").strip() == "1"


@staff.post("/conversations/{conversation_id}/messages")
def staff_message(
    conversation_id: uuid.UUID,
    body: StaffChatIn,
    conn: Conn,
    user: FrontDesk,
    guard: StaffGuard,
    request: Request,
) -> dict[str, Any]:
    conv = _staff_conv(conn, conversation_id)
    refuse_if_ended(conn, conv, user.id, "staff_message")
    if conv.mode != "human":
        raise HTTPException(status.HTTP_409_CONFLICT, "take_over_first")
    tts_form = None
    urdu_on_call = conv.channel == "voice" and re.search(r"[\u0600-\u06FF]", body.body)
    if urdu_on_call and not voice_staff_urdu_enabled(request):
        # Spoken by TTS: Urdu needs the Devanagari TTS form, which staff text does not have.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "voice_english_only")
    if urdu_on_call:
        # K-3 (ADR 0039 §9): Urdu-script staff text on a call is spoken by the Urdu voice from a
        # converted TTS form; if it cannot be converted reliably it is refused with the reason.
        from services.voice.urdu_tts import NotConvertible, to_tts  # noqa: PLC0415

        try:
            tts_form, _known, _guessed = to_tts(body.body)
        except NotConvertible as exc:
            PgAuditSink(conn).write(
                AuditEntry(
                    "user",
                    str(user.id),
                    "voice.staff_urdu_refused",
                    "chat_conversation",
                    str(conv.id),
                    conv.patient_id,
                    {"reason_code": exc.code, "chars": len(body.body)},
                )  # fmt: skip
            )
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                {
                    "code": "voice_urdu_not_convertible",
                    "reason_code": exc.code,
                    "reason": exc.message,
                },  # fmt: skip
            ) from exc
    # The same checks as English staff text, on the text as written (detectors + guard B) ...
    chk = check_staff_text(body.body, guard)
    if tts_form is not None and chk.result == "pass":
        # ... and the deterministic detectors on the form that will actually be spoken.
        from services.safety import advice_detectors, detectors  # noqa: PLC0415

        try:
            spoken = tuple(dict.fromkeys(
                f.code for f in (*detectors.scan(tts_form), *advice_detectors.scan(tts_form))
            ))  # fmt: skip
        except Exception:  # noqa: BLE001 - a detector fault is not a pass
            spoken = ("detector.error",)
        if spoken:
            chk = type(chk)("block", spoken[0], spoken, chk.verdict)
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


# -- A-3: add an ended conversation to the callback queue (ADR 0030 §5) --------------------------
CALLBACK_ALERT_KIND = "frontdesk_callback"  # listed by GET /frontdesk/callbacks
CALLBACK_REASON = "frontdesk.added"


def _callback_open(conn, conv: Conversation) -> bool:  # noqa: ANN001
    """A front-desk callback item for this conversation that is not yet marked done."""
    return bool(
        conn.execute(
            "SELECT EXISTS (SELECT 1 FROM clinic.staff_alerts a WHERE a.kind = %s "
            "AND a.session_ref_sha256 = encode(sha256(convert_to(%s, 'UTF8')), 'hex') "
            "AND COALESCE((SELECT o.outcome FROM clinic.callback_outcomes o "
            "WHERE o.alert_id = a.id ORDER BY o.created_at DESC LIMIT 1), 'open') <> 'done')",
            (CALLBACK_ALERT_KIND, conv.ref),
        ).fetchone()[0]
    )


@staff.post("/conversations/{conversation_id}/callback")
def add_to_callback_queue(
    conversation_id: uuid.UUID, conn: Conn, user: FrontDesk
) -> dict[str, Any]:
    """Put a chat or call on the callback queue (append-only staff alert, audited). Idempotent
    while an earlier item for the same conversation is still open. Codes and ids only: the
    callback list shows the registered phone, language, reason and a transcript link."""
    conv = _staff_conv(conn, conversation_id)
    with conn.transaction():
        already = _callback_open(conn, conv)
        if not already:
            PgAlertSink(conn).alert(
                Alert(
                    CALLBACK_ALERT_KIND,
                    "front_desk",
                    "review",
                    conv.ref,
                    conv.patient_id,
                    (CALLBACK_REASON,),
                )  # fmt: skip
            )
        PgAuditSink(conn).write(
            AuditEntry(
                "user",
                str(user.id),
                "frontdesk.callback_added",
                "chat_conversation",
                str(conv.id),
                conv.patient_id,
                {"channel": conv.channel, "reason": CALLBACK_REASON, "already_queued": already},
            )  # fmt: skip
        )
    return {"status": "already_queued" if already else "queued",
            **conversation(conversation_id, conn, user)}  # fmt: skip
