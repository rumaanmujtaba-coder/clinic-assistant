"""Scheduling engine and waitlist backfill (ADR 0021, ADR 0007 (b)). Deterministic; no AI.

Double booking is prevented twice, in the database:
1. every booking locks the slot row (`SELECT … FOR UPDATE`) and books only an `open` slot (or a
   `held` slot through the live waitlist offer that holds it), in one transaction;
2. the partial unique index `appointments_one_live_per_slot` refuses a second live appointment
   on a slot even if the lock were bypassed.

Every action writes an audit_log entry in the same transaction (ids and codes, never text).
Confirmations go out AFTER the commit, through `PgOutbound` (outbound gate + mock SMS outbox):
a blocked confirmation never undoes a booking, and the gate alerts the front desk.

Waitlist backfill: a cancellation (or reschedule) frees a slot -> the slot is offered to ONE
matching waitlisted patient at a time (priority from approved triage only, open escalations
first), held for `OFFER_TTL`; accept only by web button, SMS keyword `1` or DTMF `1`; anything
else goes to the front desk; decline or expiry moves to the next patient.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb

from services.frontdesk.outbound import PgOutbound
from services.safety.gate import SessionContext
from services.safety.pg import PgEscalationStore, PgSystemData
from services.safety.ports import Alert, EscalationRecord
from services.safety.provenance import (
    CLINIC_TZ,
    ProvenanceError,
    appointment_slots,
    config_slot,
    slot_time_slots,
)
from services.safety.redflag.engine import evaluate

OFFER_TTL = dt.timedelta(minutes=15)
_SEVERITY = {"EMERGENCY": "emergency", "URGENT_REVIEW": "urgent", "NURSE_REVIEW": "review"}
ACCEPT_KEY = "1"
PRIORITY = ("emergency", "urgent", "soon", "routine")


class SchedulingError(Exception):
    """`code` is returned to the client: slot_taken | not_found | not_bookable | offer_not_live |
    not_started | invalid."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Actor:
    """Who acts: a staff user, a verified patient web session, or the system (waitlist)."""

    kind: str  # user | patient_session | system
    id: str
    patient_id: uuid.UUID | None = None  # set for patient sessions: may act only on own rows


@dataclass(frozen=True)
class Confirmation:
    sent: bool
    text: str | None
    sms_sent: bool


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _audit(
    conn: psycopg.Connection,
    actor: Actor,
    action: str,
    entity_type: str,
    entity_id: object,
    patient_id: uuid.UUID | None,
    details: dict[str, Any] | None = None,
) -> None:
    actor_type = (
        "user" if actor.kind == "user" else "system" if actor.kind == "system" else "service"
    )
    actor_id = actor.id if actor.kind != "patient_session" else "frontdesk.patient_web"
    d = dict(details or {})
    if actor.kind == "patient_session":
        d["patient_session"] = True
    conn.execute(
        "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
        "patient_id, details) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (actor_type, actor_id, action, entity_type, str(entity_id), patient_id, Jsonb(d)),
    )


def _session_ref(kind: str, ref: object) -> SessionContext:
    return SessionContext(f"frontdesk:{kind}:{ref}")


class Scheduler:
    """One per request. `conn`: autocommit `clinic_app` connection."""

    def __init__(
        self,
        conn: psycopg.Connection,
        *,
        clock: Callable[[], dt.datetime] = _now,
        outbound: PgOutbound | None = None,
    ) -> None:
        self.conn = conn
        self.clock = clock
        self.outbound = outbound or PgOutbound(conn)

    # -- helpers ---------------------------------------------------------------------------
    def _patient_contact(self, patient_id: uuid.UUID) -> tuple[str | None, str]:
        row = self.conn.execute(
            "SELECT phone, preferred_language FROM clinic.patients WHERE id = %s", (patient_id,)
        ).fetchone()
        return (row[0], row[1]) if row else (None, "en")

    def _sms(self, template_key: str, patient_id: uuid.UUID, slot_id: uuid.UUID) -> bool:
        phone, lang = self._patient_contact(patient_id)
        if not phone:
            self.outbound.alerts.alert(
                Alert(
                    "outbound_blocked",
                    "front_desk",
                    "info",
                    f"frontdesk:sms:{patient_id}",
                    patient_id,
                    ("sms.no_registered_phone",),
                )
            )
            return False
        try:
            slots = {
                "clinic_name": config_slot(self.outbound.config, "clinic_name"),
                **slot_time_slots(PgSystemData(self.conn), slot_id),
            }
        except ProvenanceError:
            return False
        d = self.outbound.send_template(
            channel="sms",
            language=lang,
            template_key=template_key,
            slots=slots,
            recipient=phone,  # registered number from the record (system data)
            session=_session_ref("sms", patient_id),
            patient_id=patient_id,
        )
        return d.allowed

    def _web_confirmation(
        self, appointment_id: uuid.UUID, patient_id: uuid.UUID, session: SessionContext | None
    ) -> tuple[bool, str | None]:
        if session is None:
            return False, None
        lang = self._patient_contact(patient_id)[1]
        try:
            slots = appointment_slots(PgSystemData(self.conn), appointment_id, patient_id)
        except ProvenanceError:
            return False, None
        d = self.outbound.send_template(
            channel="web",
            language=lang,
            template_key="booking.appointment_confirmed",
            slots=slots,
            recipient=session.session_ref,
            session=session,
            patient_id=patient_id,
        )
        return d.allowed, d.text if d.allowed else None

    def _lock_appointment(self, appointment_id: uuid.UUID, actor: Actor) -> tuple:
        row = self.conn.execute(
            "SELECT a.id, a.patient_id, a.slot_id, a.status, s.starts_at "
            "FROM clinic.appointments a JOIN clinic.slots s ON s.id = a.slot_id "
            "WHERE a.id = %s FOR UPDATE OF a",
            (appointment_id,),
        ).fetchone()
        if row is None or (actor.patient_id is not None and row[1] != actor.patient_id):
            raise SchedulingError("not_found")  # another patient's appointment: not found
        return row

    def _book_locked(
        self,
        patient_id: uuid.UUID,
        slot_id: uuid.UUID,
        via: str,
        actor: Actor,
        *,
        allow_held_by_offer: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """Inside a transaction. Locks the slot row, books it, audits."""
        slot = self.conn.execute(
            "SELECT s.id, s.provider_id, s.status, s.starts_at, p.active FROM clinic.slots s "
            "JOIN clinic.providers p ON p.id = s.provider_id WHERE s.id = %s FOR UPDATE OF s",
            (slot_id,),
        ).fetchone()
        if slot is None or not slot[4]:
            raise SchedulingError("not_found")
        if slot[3] <= self.clock():
            raise SchedulingError("not_bookable")
        if slot[2] == "held" and allow_held_by_offer is not None:
            pass
        elif slot[2] != "open":
            raise SchedulingError("slot_taken")
        try:
            with self.conn.transaction():  # savepoint: the unique index is the second line
                appt = self.conn.execute(
                    "INSERT INTO clinic.appointments (patient_id, slot_id, provider_id, "
                    "booked_via, booked_by) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (
                        patient_id,
                        slot_id,
                        slot[1],
                        via,
                        uuid.UUID(actor.id) if actor.kind == "user" else None,
                    ),
                ).fetchone()[0]
        except pg_errors.UniqueViolation:
            raise SchedulingError("slot_taken") from None
        self.conn.execute("UPDATE clinic.slots SET status = 'booked' WHERE id = %s", (slot_id,))
        _audit(
            self.conn,
            actor,
            "appointment.booked",
            "appointment",
            appt,
            patient_id,
            {
                "slot_id": str(slot_id),
                "booked_via": via,
                "waitlist_offer_id": str(allow_held_by_offer) if allow_held_by_offer else None,
            },
        )
        return appt

    def _free_slot(self, slot_id: uuid.UUID) -> None:
        self.conn.execute(
            "UPDATE clinic.slots SET status = 'open' "
            "WHERE id = %s AND status IN ('booked', 'held')",
            (slot_id,),
        )

    # -- booking ---------------------------------------------------------------------------
    def book(
        self,
        patient_id: uuid.UUID,
        slot_id: uuid.UUID,
        *,
        via: str,
        actor: Actor,
        web_session: SessionContext | None = None,
    ) -> tuple[uuid.UUID, Confirmation]:
        if actor.patient_id is not None and actor.patient_id != patient_id:
            raise SchedulingError("not_found")
        with self.conn.transaction():
            appt = self._book_locked(patient_id, slot_id, via, actor)
        return appt, self._confirm(appt, patient_id, slot_id, "booking.confirmed_sms", web_session)

    def _confirm(
        self,
        appt: uuid.UUID,
        patient_id: uuid.UUID,
        slot_id: uuid.UUID,
        sms_key: str,
        web_session: SessionContext | None,
    ) -> Confirmation:
        sent, text = self._web_confirmation(appt, patient_id, web_session)
        sms = self._sms(sms_key, patient_id, slot_id)
        return Confirmation(sent, text, sms)

    def cancel(
        self, appointment_id: uuid.UUID, *, actor: Actor, reason_code: str = "patient_request"
    ) -> tuple[uuid.UUID, Confirmation]:
        with self.conn.transaction():
            _id, patient_id, slot_id, status, starts_at = self._lock_appointment(
                appointment_id, actor
            )
            if status != "booked":
                raise SchedulingError("invalid")
            self.conn.execute(
                "UPDATE clinic.appointments SET status = 'cancelled', cancelled_at = %s "
                "WHERE id = %s",
                (self.clock(), appointment_id),
            )
            self._free_slot(slot_id)
            _audit(
                self.conn,
                actor,
                "appointment.cancelled",
                "appointment",
                appointment_id,
                patient_id,
                {"slot_id": str(slot_id), "reason_code": reason_code},
            )
        sms = self._sms("booking.cancelled_sms", patient_id, slot_id)
        if starts_at > self.clock():
            Waitlist(self.conn, clock=self.clock, scheduler=self).offer_next(slot_id)
        return appointment_id, Confirmation(False, None, sms)

    def no_show(self, appointment_id: uuid.UUID, *, actor: Actor) -> uuid.UUID:
        with self.conn.transaction():
            _id, patient_id, slot_id, status, starts_at = self._lock_appointment(
                appointment_id, actor
            )
            if status != "booked":
                raise SchedulingError("invalid")
            if starts_at > self.clock():
                raise SchedulingError("not_started")
            self.conn.execute(
                "UPDATE clinic.appointments SET status = 'no_show' WHERE id = %s",
                (appointment_id,),
            )
            _audit(
                self.conn,
                actor,
                "appointment.no_show",
                "appointment",
                appointment_id,
                patient_id,
                {"slot_id": str(slot_id)},
            )
        return appointment_id

    def reschedule(
        self,
        appointment_id: uuid.UUID,
        new_slot_id: uuid.UUID,
        *,
        actor: Actor,
        via: str,
        web_session: SessionContext | None = None,
    ) -> tuple[uuid.UUID, Confirmation]:
        with self.conn.transaction():
            _id, patient_id, old_slot, status, old_start = self._lock_appointment(
                appointment_id, actor
            )
            if status != "booked":
                raise SchedulingError("invalid")
            if old_slot == new_slot_id:
                raise SchedulingError("invalid")
            new_appt = self._book_locked(patient_id, new_slot_id, via, actor)
            self.conn.execute(
                "UPDATE clinic.appointments SET status = 'cancelled', cancelled_at = %s "
                "WHERE id = %s",
                (self.clock(), appointment_id),
            )
            self._free_slot(old_slot)
            _audit(
                self.conn,
                actor,
                "appointment.rescheduled",
                "appointment",
                new_appt,
                patient_id,
                {
                    "from_appointment_id": str(appointment_id),
                    "from_slot_id": str(old_slot),
                    "to_slot_id": str(new_slot_id),
                },
            )
        conf = self._confirm(
            new_appt, patient_id, new_slot_id, "booking.rescheduled_sms", web_session
        )
        if old_start > self.clock():
            Waitlist(self.conn, clock=self.clock, scheduler=self).offer_next(old_slot)
        return new_appt, conf


def _fold_reply(body: str) -> str:
    """Digits in any script -> ASCII; strip whitespace. Nothing else is interpreted."""
    out = []
    for ch in unicodedata.normalize("NFKC", body).strip():
        d = unicodedata.digit(ch, None)
        out.append(str(d) if d is not None else ch)
    return "".join(out)


class Waitlist:
    def __init__(
        self,
        conn: psycopg.Connection,
        *,
        clock: Callable[[], dt.datetime] = _now,
        scheduler: Scheduler | None = None,
    ) -> None:
        self.conn = conn
        self.clock = clock
        self.scheduler = scheduler or Scheduler(conn, clock=clock)

    def join(
        self,
        patient_id: uuid.UUID,
        *,
        earliest: dt.date,
        latest: dt.date,
        actor: Actor,
        specialty: str | None = None,
        provider_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        if actor.patient_id is not None and actor.patient_id != patient_id:
            raise SchedulingError("not_found")
        if (specialty is None) == (provider_id is None) or latest < earliest:
            raise SchedulingError("invalid")
        with self.conn.transaction():
            wid = self.conn.execute(
                "INSERT INTO clinic.waitlist (patient_id, provider_id, specialty, earliest, "
                "latest) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (patient_id, provider_id, specialty, earliest, latest),
            ).fetchone()[0]
            _audit(
                self.conn,
                actor,
                "waitlist.joined",
                "waitlist",
                wid,
                patient_id,
                {"provider_id": str(provider_id) if provider_id else None, "specialty": specialty},
            )
        return wid

    def ranked_candidates(self, slot_id: uuid.UUID) -> list[tuple[uuid.UUID, uuid.UUID, str]]:
        """(waitlist id, patient id, priority) in offer order. Priority comes ONLY from approved
        triage results; a patient with an open escalation always ranks first (never
        deprioritised); then waitlist age."""
        rows = self.conn.execute(
            """
            WITH s AS (
              SELECT s.id, s.provider_id, p.specialty,
                     (s.starts_at AT TIME ZONE INTERVAL '+05:00')::date AS d
                FROM clinic.slots s JOIN clinic.providers p ON p.id = s.provider_id
               WHERE s.id = %(slot)s)
            SELECT w.id, w.patient_id,
                   EXISTS (SELECT 1 FROM clinic.escalation_status e
                            WHERE e.patient_id = w.patient_id AND e.is_open) AS open_esc,
                   (SELECT t.urgency FROM clinic.triage_results t
                     WHERE t.patient_id = w.patient_id AND t.state = 'approved'
                     ORDER BY t.approved_at DESC LIMIT 1) AS urgency,
                   w.created_at
              FROM clinic.waitlist w, s
             WHERE w.status = 'waiting'
               AND (w.provider_id = s.provider_id
                    OR (w.provider_id IS NULL AND w.specialty = s.specialty))
               AND s.d BETWEEN w.earliest AND w.latest
               AND NOT EXISTS (SELECT 1 FROM clinic.waitlist_offers o
                                WHERE o.slot_id = s.id AND o.patient_id = w.patient_id)
               AND NOT EXISTS (SELECT 1 FROM clinic.appointments a
                                WHERE a.slot_id = s.id AND a.patient_id = w.patient_id
                                  AND a.status = 'booked')
            """,
            {"slot": slot_id},
        ).fetchall()

        def key(r: tuple) -> tuple:
            urgency = r[3] if r[3] in PRIORITY else "routine"
            return (0 if r[2] else 1, PRIORITY.index(urgency), r[4], str(r[0]))

        out = []
        seen: set[uuid.UUID] = set()
        for r in sorted(rows, key=key):
            if r[1] in seen:  # one offer per patient per slot
                continue
            seen.add(r[1])
            out.append((r[0], r[1], "emergency" if r[2] else (r[3] or "routine")))
        return out

    def offer_next(self, slot_id: uuid.UUID) -> uuid.UUID | None:
        system = Actor("system", "frontdesk.waitlist")
        with self.conn.transaction():
            slot = self.conn.execute(
                "SELECT status, starts_at FROM clinic.slots WHERE id = %s FOR UPDATE",
                (slot_id,),
            ).fetchone()
            if slot is None or slot[0] != "open" or slot[1] <= self.clock() + OFFER_TTL:
                return None
            live = self.conn.execute(
                "SELECT 1 FROM clinic.waitlist_offers WHERE slot_id = %s AND status = 'offered'",
                (slot_id,),
            ).fetchone()
            if live:
                return None
            ranked = self.ranked_candidates(slot_id)
            if not ranked:
                return None
            wid, patient_id, priority = ranked[0]
            now = self.clock()
            expires = now + OFFER_TTL
            offer = self.conn.execute(
                "INSERT INTO clinic.waitlist_offers (waitlist_id, patient_id, slot_id, offered_at, "
                "expires_at) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (wid, patient_id, slot_id, now, expires),
            ).fetchone()[0]
            self.conn.execute("UPDATE clinic.slots SET status = 'held' WHERE id = %s", (slot_id,))
            self.conn.execute(
                "UPDATE clinic.waitlist SET status = 'offered', offered_slot_id = %s, "
                "offer_expires_at = %s WHERE id = %s",
                (slot_id, expires, wid),
            )
            _audit(
                self.conn,
                system,
                "waitlist.offered",
                "waitlist_offer",
                offer,
                patient_id,
                {
                    "slot_id": str(slot_id),
                    "waitlist_id": str(wid),
                    "priority": priority,
                    "expires_at": expires.isoformat(),
                },
            )
        sms = self.scheduler._sms("waitlist.offer_sms", patient_id, slot_id)
        with self.conn.transaction():
            _audit(
                self.conn,
                system,
                "waitlist.offer_message",
                "waitlist_offer",
                offer,
                patient_id,
                {"sms_sent": sms},
            )
        return offer

    def _close_offer(
        self, offer_id: uuid.UUID, status: str, channel: str, actor: Actor, reason: str
    ) -> uuid.UUID:
        """Inside a transaction: offer -> declined/expired/to_front_desk, entry back to
        waiting, slot released. Returns the slot id (the caller re-offers it after commit)."""
        row = self.conn.execute(
            "UPDATE clinic.waitlist_offers SET status = %s, responded_at = %s, "
            "response_channel = %s WHERE id = %s AND status = 'offered' "
            "RETURNING waitlist_id, patient_id, slot_id",
            (status, self.clock(), channel, offer_id),
        ).fetchone()
        if row is None:
            raise SchedulingError("offer_not_live")
        wid, patient_id, slot_id = row
        self.conn.execute(
            "UPDATE clinic.waitlist SET status = 'waiting' WHERE id = %s AND status = 'offered'",
            (wid,),
        )
        self.conn.execute(
            "UPDATE clinic.slots SET status = 'open' WHERE id = %s AND status = 'held'", (slot_id,)
        )
        _audit(
            self.conn,
            actor,
            f"waitlist.offer_{status}",
            "waitlist_offer",
            offer_id,
            patient_id,
            {"slot_id": str(slot_id), "channel": channel, "reason_code": reason},
        )
        return slot_id

    def expire_due(self) -> int:
        """Expire every live offer past its hold time and offer the slot to the next patient."""
        due = self.conn.execute(
            "SELECT id FROM clinic.waitlist_offers WHERE status = 'offered' AND expires_at <= %s",
            (self.clock(),),
        ).fetchall()
        n = 0
        for (oid,) in due:
            try:
                with self.conn.transaction():
                    self.conn.execute(
                        "SELECT 1 FROM clinic.waitlist_offers WHERE id = %s FOR UPDATE", (oid,)
                    )
                    slot = self._close_offer(
                        oid,
                        "expired",
                        "system",
                        Actor("system", "frontdesk.waitlist"),
                        "waitlist.hold_expired",
                    )
            except SchedulingError:
                continue
            n += 1
            self.offer_next(slot)
        return n

    def accept(
        self,
        offer_id: uuid.UUID,
        *,
        channel: str,
        actor: Actor,
        web_session: SessionContext | None = None,
    ) -> tuple[uuid.UUID, Confirmation]:
        """Structured acceptance only (web button, SMS keyword 1, DTMF 1). First valid accept
        wins; an expired, declined or already-taken offer is refused."""
        via = {"web": "web", "sms": "sms", "voice": "voice"}[channel]
        with self.conn.transaction():
            off = self.conn.execute(
                "SELECT id, waitlist_id, patient_id, slot_id, status, expires_at "
                "FROM clinic.waitlist_offers WHERE id = %s FOR UPDATE",
                (offer_id,),
            ).fetchone()
            if off is None or (actor.patient_id is not None and off[2] != actor.patient_id):
                raise SchedulingError("not_found")
            if off[4] != "offered" or off[5] <= self.clock():
                raise SchedulingError("offer_not_live")
            _o, wid, patient_id, slot_id, _s, _e = off
            appt = self.scheduler._book_locked(
                patient_id, slot_id, via, actor, allow_held_by_offer=offer_id
            )
            self.conn.execute(
                "UPDATE clinic.waitlist_offers SET status = 'accepted', responded_at = %s, "
                "response_channel = %s, appointment_id = %s WHERE id = %s",
                (self.clock(), channel, appt, offer_id),
            )
            self.conn.execute(
                "UPDATE clinic.waitlist SET status = 'accepted' WHERE id = %s", (wid,)
            )
            _audit(
                self.conn,
                actor,
                "waitlist.offer_accepted",
                "waitlist_offer",
                offer_id,
                patient_id,
                {"slot_id": str(slot_id), "channel": channel, "appointment_id": str(appt)},
            )
        return appt, self.scheduler._confirm(
            appt, patient_id, slot_id, "booking.confirmed_sms", web_session
        )

    def decline(self, offer_id: uuid.UUID, *, channel: str, actor: Actor) -> uuid.UUID:
        with self.conn.transaction():
            off = self.conn.execute(
                "SELECT patient_id FROM clinic.waitlist_offers WHERE id = %s FOR UPDATE",
                (offer_id,),
            ).fetchone()
            if off is None or (actor.patient_id is not None and off[0] != actor.patient_id):
                raise SchedulingError("not_found")
            slot = self._close_offer(offer_id, "declined", channel, actor, "waitlist.declined")
        self.offer_next(slot)
        return slot

    def leave(
        self,
        waitlist_id: uuid.UUID,
        *,
        channel: str,
        actor: Actor,
        on_left: Callable[[uuid.UUID, bool], None] | None = None,
    ) -> uuid.UUID:
        """The patient leaves the waitlist (Phase 6 part 2b). A live offer to them is withdrawn
        and its slot goes to the next patient; the entry ends as `cancelled`; audited.

        `on_left(patient_id, offer_withdrawn)` runs inside the same transaction (the front desk's
        removal records its reason there: all or nothing). Returns the patient id."""
        slot = None
        with self.conn.transaction():
            row = self.conn.execute(
                "SELECT patient_id, status FROM clinic.waitlist WHERE id = %s FOR UPDATE",
                (waitlist_id,),
            ).fetchone()
            if row is None or (actor.patient_id is not None and row[0] != actor.patient_id):
                raise SchedulingError("not_found")
            if row[1] not in ("waiting", "offered"):
                raise SchedulingError("invalid")
            live = self.conn.execute(
                "SELECT id FROM clinic.waitlist_offers WHERE waitlist_id = %s "
                "AND status = 'offered' FOR UPDATE",
                (waitlist_id,),
            ).fetchone()
            if live is not None:
                slot = self._close_offer(live[0], "withdrawn", channel, actor, "waitlist.left")
            self.conn.execute(
                "UPDATE clinic.waitlist SET status = 'cancelled' WHERE id = %s", (waitlist_id,)
            )
            _audit(
                self.conn,
                actor,
                "waitlist.left",
                "waitlist",
                waitlist_id,
                row[0],
                {"channel": channel, "offer_withdrawn": live is not None},
            )
            if on_left is not None:
                on_left(row[0], live is not None)
        if slot is not None:
            self.offer_next(slot)
        return row[0]

    def structured_reply(self, *, channel: str, from_ref: str, key: str) -> str:
        """SMS keyword / DTMF key from a registered phone. Exactly `1` with exactly one live
        offer to that phone accepts; ANYTHING else goes to the front desk (never interpreted).

        Returns accepted | to_front_desk | no_live_offer."""
        reply = _fold_reply(key)
        now = self.clock()
        live = self.conn.execute(
            "SELECT o.id, o.patient_id FROM clinic.waitlist_offers o "
            "JOIN clinic.patients p ON p.id = o.patient_id "
            "WHERE p.phone = %s AND o.status = 'offered' AND o.expires_at > %s",
            (from_ref, now),
        ).fetchall()
        actor = Actor("system", f"frontdesk.waitlist.{channel}")
        if reply == ACCEPT_KEY and len(live) == 1:
            try:
                self.accept(live[0][0], channel=channel, actor=actor)
                return "accepted"
            except SchedulingError:
                pass
        patient_id = live[0][1] if len(live) == 1 else None
        if not live:
            outcome, reason = "no_live_offer", "waitlist.reply_without_live_offer"
        else:
            outcome = "to_front_desk"
            reason = (
                "waitlist.reply_ambiguous_offers" if len(live) > 1 else "waitlist.reply_not_accept"
            )
        ref_sha = hashlib.sha256(from_ref.encode()).hexdigest()
        # Free text is never interpreted as an answer, but the red-flag RULES run on it first
        # (deterministic, no model; ADR 0007 (b)). A hit raises an escalation (append-only).
        severity, esc_id, reasons = "review", None, (reason,)
        if reply != ACCEPT_KEY:
            rf = evaluate(key)
            if rf.escalates:
                severity = _SEVERITY[rf.route.name]
                reasons = (reason, *(f"rules.{c}" for c in rf.reason_codes))
                esc_id = PgEscalationStore(self.conn).raise_escalation(
                    EscalationRecord(
                        patient_id,
                        f"waitlist-{channel}-{ref_sha[:32]}",
                        channel,
                        "rules",
                        severity,
                        tuple(rf.reason_codes),
                        lexicon_version=rf.lexicon_version,
                    )
                )
        with self.conn.transaction():
            self.scheduler.outbound.alerts.alert(
                Alert(
                    "waitlist_reply",
                    "front_desk",
                    severity,
                    f"frontdesk:{channel}:{ref_sha}",
                    patient_id,
                    reasons,
                    escalation_id=esc_id,
                )
            )
            _audit(
                self.conn,
                actor,
                "waitlist.reply_to_front_desk",
                "waitlist_reply",
                ref_sha,
                patient_id,
                {"channel": channel, "outcome": outcome, "reason_code": reason},
            )
        return outcome


def local_day_bounds(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    start = dt.datetime.combine(day, dt.time(0, 0), CLINIC_TZ)
    return start, start + dt.timedelta(days=1)
