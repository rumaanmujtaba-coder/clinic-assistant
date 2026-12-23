"""Staff quick replies (owner item, 2026-12-22): a short CLOSED list of pre-approved templates a
front-desk user who owns a conversation can send when guard B is unavailable (staff free text
then fails closed, ADR 0022).

- The list is closed in code (`QUICK_REPLY_KEYS`); any other key is refused (422) before
  anything is looked up or sent.
- Each reply is an ordinary catalog template (`staff.quick.*`): guard B ran on it at APPROVAL time
  (rule 1 stage 1) like every template. At runtime it goes through the ONE outbound gate
  (approved and current, channel allowed, no slots, deterministic detectors, audit before
  delivery) and needs no runtime guard B call, because it carries no non-template text.
- The gate refuses AI sends while staff own a conversation (`human_takeover`). A quick reply is
  NOT an AI send: it is chosen and sent by the staff member who owns the conversation (mode must
  be `human`, front-desk role), so it is offered to the gate as a staff send.
- Recorded in the transcript as a `staff` line (author = the staff user) linked to its gated
  patient_messages row, and audited as `staff.quick_reply` (template key, staff user id, gate
  result).
- Calls (owner 2026-12-22, ADR 0032 §7): during a call takeover the reply is sent on the VOICE
  channel (the gate renders the approved TTS form) and the call speaks it from the approved
  template audio (`VoiceBrain.staff_utterance`: template key, approved version and content
  hash), exactly as in chat: no runtime guard B, audited.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal, get_args

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from services.chat.api import _staff_conv, conversation, refuse_if_ended
from services.chat.engine import ChatOutbound
from services.frontdesk.api import Conn, FrontDesk
from services.frontdesk.outbound import _PgTransport
from services.safety.gate import OutboundMessage, SessionContext
from services.safety.ports import AuditEntry

staff = APIRouter(prefix="/frontdesk", tags=["frontdesk"])

QuickReplyKey = Literal["staff.quick.call_shortly", "staff.quick.please_hold"]
QUICK_REPLY_KEYS: tuple[str, ...] = get_args(QuickReplyKey)


class QuickReplyIn(BaseModel):
    key: QuickReplyKey  # closed list: anything else is a 422


class _StaffQuickTransport(_PgTransport):
    """After the gate passed: the patient_messages record AND a `staff` transcript line (author =
    the staff member), in one transaction."""

    owner: _StaffQuickOutbound

    def deliver(self, recipient: str, text: str, *, message_id: str) -> None:
        p = self.owner._pending[message_id]
        with self.owner.conn.transaction():
            super().deliver(recipient, text, message_id=message_id)
            self.owner.conn.execute(
                "INSERT INTO clinic.chat_messages (conversation_id, role, body_text, "
                "template_key, patient_message_id, author_id) "
                "VALUES (%s, 'staff', %s, %s, %s, %s)",
                (self.owner.conversation_id, text, p.template_key, message_id,
                 self.owner.author_id),
            )  # fmt: skip


class _StaffQuickOutbound(ChatOutbound):
    def __init__(self, conn, conversation_id: uuid.UUID, author_id: uuid.UUID,  # noqa: ANN001
                 channel: str = "chat") -> None:  # fmt: skip
        self.author_id = author_id
        super().__init__(conn, conversation_id, channel=channel)

    def transport_for(self, channel: str) -> _StaffQuickTransport:  # type: ignore[override]
        return _StaffQuickTransport(self, channel)


@staff.get("/quick-replies")
def quick_replies(_: FrontDesk) -> list[str]:
    return list(QUICK_REPLY_KEYS)


@staff.post("/conversations/{conversation_id}/quick-replies")
def send_quick_reply(
    conversation_id: uuid.UUID, body: QuickReplyIn, conn: Conn, user: FrontDesk
) -> dict[str, Any]:
    if body.key not in QUICK_REPLY_KEYS:  # defence in depth behind the Literal
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "not_a_quick_reply")
    conv = _staff_conv(conn, conversation_id)
    refuse_if_ended(conn, conv, user.id, "quick_reply")  # A-3: nobody is there to read it
    if conv.mode != "human":
        raise HTTPException(status.HTTP_409_CONFLICT, "take_over_first")
    channel = "voice" if conv.channel == "voice" else "chat"
    out = _StaffQuickOutbound(conn, conv.id, user.id, channel)
    decision = out.sender.send(
        OutboundMessage(
            channel=channel,
            language=conv.language,
            template_key=body.key,
            slots={},
            # A staff send by the owner of the conversation, not an AI send (module docstring).
            session=SessionContext(conv.ref, None, human_takeover=False),
            recipient=conv.ref,
            patient_id=conv.patient_id,
        )
    )
    out.audit.write(
        AuditEntry(
            "user",
            str(user.id),
            "staff.quick_reply",
            "chat_conversation",
            str(conv.id),
            conv.patient_id,
            {
                "template_key": body.key,
                "staff_user_id": str(user.id),
                "result": "pass" if decision.allowed else "block",
                "reason_code": decision.reason_code,
                "runtime_guard_b": False,
            },
        )  # fmt: skip
    )
    return {
        "status": "sent" if decision.allowed else "blocked",
        "reason_code": decision.reason_code,
        **conversation(conversation_id, conn, user),
    }
