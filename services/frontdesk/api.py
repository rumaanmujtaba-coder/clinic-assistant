"""HTTP API of the non-AI front desk (contract: docs/design/frontdesk-api.md; ADR 0021).

Synchronous endpoints (FastAPI runs them in its thread pool) over a per-request psycopg
connection as `clinic_app`. No endpoint here calls a model service (H13-C1).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import time
import urllib.request
import uuid
from collections.abc import Iterator
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from services.api.auth import CurrentUser, require_roles
from services.frontdesk import identity_web
from services.frontdesk.scheduling import (
    Actor,
    Confirmation,
    Scheduler,
    SchedulingError,
    Waitlist,
    local_day_bounds,
)
from services.safety.config import load_config
from services.safety.gate import SessionContext

public = APIRouter(prefix="/public", tags=["public"])
patient = APIRouter(prefix="/patient", tags=["patient"])
frontdesk = APIRouter(prefix="/frontdesk", tags=["frontdesk"])


# -- plumbing ------------------------------------------------------------------------------------
def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    settings = request.app.state.settings
    with psycopg.connect(
        **settings.conn_kwargs("app", request.app.state.db_name),  # type: ignore[arg-type]
        autocommit=True,
        options="-c search_path=clinic -c statement_timeout=15000",
        connect_timeout=5,
    ) as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]
FrontDesk = Annotated[CurrentUser, Depends(require_roles("front_desk"))]
FrontDeskRead = Annotated[CurrentUser, Depends(require_roles("front_desk", "admin"))]

_ERR = {
    "slot_taken": status.HTTP_409_CONFLICT,
    "offer_not_live": status.HTTP_409_CONFLICT,
    "not_found": status.HTTP_404_NOT_FOUND,
    "not_bookable": status.HTTP_409_CONFLICT,
    "not_started": status.HTTP_409_CONFLICT,
    "invalid": status.HTTP_422_UNPROCESSABLE_CONTENT,
}


def _raise(exc: SchedulingError) -> None:
    raise HTTPException(_ERR.get(exc.code, 400), exc.code) from None


class PatientSession(BaseModel):
    patient_id: uuid.UUID
    session_id: str

    @property
    def context(self) -> SessionContext:
        return SessionContext(f"web:{self.session_id}", self.patient_id)

    @property
    def actor(self) -> Actor:
        return Actor("patient_session", self.session_id, self.patient_id)


def get_patient_session(
    conn: Conn, x_patient_session: Annotated[str | None, Header()] = None
) -> PatientSession:
    found = identity_web.session_patient(conn, x_patient_session)
    if found is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "verification_required")
    return PatientSession(patient_id=found[0], session_id=found[1])


Verified = Annotated[PatientSession, Depends(get_patient_session)]


# -- models --------------------------------------------------------------------------------------
class SlotOut(BaseModel):
    id: uuid.UUID
    provider_id: uuid.UUID
    provider_name: str
    specialty: str
    starts_at: dt.datetime
    ends_at: dt.datetime


class ProviderOut(BaseModel):
    id: uuid.UUID
    display_name: str
    specialty: str


class AppointmentOut(BaseModel):
    id: uuid.UUID
    slot_id: uuid.UUID
    provider_id: uuid.UUID
    provider_name: str
    specialty: str
    starts_at: dt.datetime
    ends_at: dt.datetime
    status: str
    booked_via: str


# H12-C3 (owner decision 2026-12-07, ADR 0022 §2): what a verified patient sees of their OWN
# appointments is plain data with ADMINISTRATIVE fields only: provider, date and time
# (starts_at / ends_at), location, plus the appointment's booking status and the ids the page
# needs to reschedule or cancel. Never notes, results, diagnoses, reason codes or specialty (a
# specialty can imply a condition). Closed set: tests/safety/test_h12_impersonation.py pins it.
PATIENT_APPOINTMENT_FIELDS = (
    "id",
    "slot_id",
    "provider_id",
    "provider_name",
    "starts_at",
    "ends_at",
    "location",
    "status",
)


class LocationOut(BaseModel):
    en: str
    ur: str


class PatientAppointmentOut(BaseModel):
    id: uuid.UUID
    slot_id: uuid.UUID
    provider_id: uuid.UUID
    provider_name: str
    starts_at: dt.datetime
    ends_at: dt.datetime
    location: LocationOut
    status: str


class ConfirmationOut(BaseModel):
    sent: bool
    text: str | None
    sms_sent: bool


class BookingResult(BaseModel):
    appointment: AppointmentOut
    confirmation: ConfirmationOut


class PatientBookingResult(BaseModel):
    appointment: PatientAppointmentOut
    confirmation: ConfirmationOut


class OfferOut(BaseModel):
    id: uuid.UUID
    slot_id: uuid.UUID
    starts_at: dt.datetime
    provider_name: str
    expires_at: dt.datetime


class WaitlistOut(BaseModel):
    id: uuid.UUID
    specialty: str | None
    provider_id: uuid.UUID | None
    provider_name: str | None
    earliest: dt.date
    latest: dt.date
    status: str
    created_at: dt.datetime
    offer: OfferOut | None = None


class StaffWaitlistOut(WaitlistOut):
    patient_id: uuid.UUID
    patient_name: str
    mrn: str
    priority: str


class SlotIn(BaseModel):
    slot_id: uuid.UUID


class WaitlistIn(BaseModel):
    specialty: str | None = Field(default=None, pattern=r"^[a-z0-9_]{2,40}$")
    provider_id: uuid.UUID | None = None
    earliest: dt.date
    latest: dt.date


# -- shared queries ------------------------------------------------------------------------------
_APPT_SQL = (
    "SELECT a.id, a.slot_id, a.provider_id, p.display_name, p.specialty, s.starts_at, s.ends_at, "
    "a.status, a.booked_via FROM clinic.appointments a JOIN clinic.slots s ON s.id = a.slot_id "
    "JOIN clinic.providers p ON p.id = a.provider_id "
)


def _appointment(conn: psycopg.Connection, appt_id: uuid.UUID) -> AppointmentOut:
    r = conn.execute(_APPT_SQL + "WHERE a.id = %s", (appt_id,)).fetchone()
    return AppointmentOut(
        id=r[0],
        slot_id=r[1],
        provider_id=r[2],
        provider_name=r[3],
        specialty=r[4],
        starts_at=r[5],
        ends_at=r[6],
        status=r[7],
        booked_via=r[8],
    )


def _result(conn: psycopg.Connection, appt_id: uuid.UUID, c: Confirmation) -> BookingResult:
    return BookingResult(
        appointment=_appointment(conn, appt_id),
        confirmation=ConfirmationOut(sent=c.sent, text=c.text, sms_sent=c.sms_sent),
    )


def _location() -> LocationOut:
    """Single-site clinic: the location is the configured clinic name (system data)."""
    name = load_config().clinic_name
    return LocationOut(en=name.en, ur=name.ur_display)


def _patient_view(a: AppointmentOut) -> PatientAppointmentOut:
    """Copies ONLY the administrative fields (H12-C3); everything else is dropped here."""
    return PatientAppointmentOut(
        id=a.id,
        slot_id=a.slot_id,
        provider_id=a.provider_id,
        provider_name=a.provider_name,
        starts_at=a.starts_at,
        ends_at=a.ends_at,
        location=_location(),
        status=a.status,
    )


def _patient_result(
    conn: psycopg.Connection, appt_id: uuid.UUID, c: Confirmation
) -> PatientBookingResult:
    return PatientBookingResult(
        appointment=_patient_view(_appointment(conn, appt_id)),
        confirmation=ConfirmationOut(sent=c.sent, text=c.text, sms_sent=c.sms_sent),
    )


_WHERE = {
    "patient": "w.patient_id = %s",
    "id": "w.id = %s",
    "live": "w.status IN ('waiting', 'offered')",
}


def _waitlist_rows(conn: psycopg.Connection, where: str, params: tuple) -> list[dict[str, Any]]:
    rows = conn.execute(
        sql.SQL(
            "SELECT w.id, w.specialty, w.provider_id, pr.display_name, w.earliest, w.latest, "
            "w.status, w.created_at, o.id, o.slot_id, s.starts_at, sp.display_name, o.expires_at, "
            "w.patient_id, pa.given_name || ' ' || pa.family_name, pa.mrn "
            "FROM clinic.waitlist w JOIN clinic.patients pa ON pa.id = w.patient_id "
            "LEFT JOIN clinic.providers pr ON pr.id = w.provider_id "
            "LEFT JOIN clinic.waitlist_offers o ON o.waitlist_id = w.id AND o.status = 'offered' "
            "LEFT JOIN clinic.slots s ON s.id = o.slot_id "
            "LEFT JOIN clinic.providers sp ON sp.id = s.provider_id "
            "WHERE {where} ORDER BY w.created_at"
        ).format(where=sql.SQL(_WHERE[where])),
        params,
    ).fetchall()
    out = []
    for r in rows:
        offer = (
            OfferOut(id=r[8], slot_id=r[9], starts_at=r[10], provider_name=r[11], expires_at=r[12])
            if r[8]
            else None
        )
        out.append(
            {
                "id": r[0],
                "specialty": r[1],
                "provider_id": r[2],
                "provider_name": r[3],
                "earliest": r[4],
                "latest": r[5],
                "status": r[6],
                "created_at": r[7],
                "offer": offer,
                "patient_id": r[13],
                "patient_name": r[14],
                "mrn": r[15],
            }
        )
    return out


# -- public --------------------------------------------------------------------------------------
_STATUS_CACHE: dict[str, tuple[float, str]] = {}


def ai_assistant_status(url: str) -> str:
    """'available' only if the configured on-premises AI health endpoint answers within 0.5 s.
    No URL configured (part 2a: no patient chat yet) = 'limited'. Cached for 15 s."""
    if not url:
        return "limited"
    now = time.monotonic()
    hit = _STATUS_CACHE.get(url)
    if hit and now - hit[0] < 15:
        return hit[1]
    try:
        with urllib.request.urlopen(url, timeout=0.5) as r:  # noqa: S310 - configured local URL
            value = "available" if r.status == 200 else "limited"
    except Exception:  # noqa: BLE001 - any failure = limited (fail toward the human paths)
        value = "limited"
    _STATUS_CACHE[url] = (now, value)
    return value


@public.get("/status")
def public_status(request: Request) -> dict[str, str]:
    settings = request.app.state.settings
    return {
        "assistant": ai_assistant_status(settings.clinic_ai_health_url),
        "clinic_phone": load_config().clinic_phone,
    }


@public.get("/specialties")
def specialties(conn: Conn) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT specialty FROM clinic.providers WHERE active ORDER BY specialty"
    ).fetchall()
    return [r[0] for r in rows]


@public.get("/providers", response_model=list[ProviderOut])
def providers(conn: Conn, specialty: str | None = None) -> list[ProviderOut]:
    rows = conn.execute(
        "SELECT id, display_name, specialty FROM clinic.providers WHERE active "
        "AND (%(sp)s::text IS NULL OR specialty = %(sp)s) ORDER BY display_name",
        {"sp": specialty},
    ).fetchall()
    return [ProviderOut(id=r[0], display_name=r[1], specialty=r[2]) for r in rows]


@public.get("/slots", response_model=list[SlotOut])
def open_slots(
    conn: Conn,
    date: dt.date,
    specialty: str | None = None,
    provider_id: uuid.UUID | None = None,
) -> list[SlotOut]:
    start, end = local_day_bounds(date)
    rows = conn.execute(
        "SELECT s.id, s.provider_id, p.display_name, p.specialty, s.starts_at, s.ends_at "
        "FROM clinic.slots s JOIN clinic.providers p ON p.id = s.provider_id "
        "WHERE s.status = 'open' AND p.active AND s.starts_at >= %(a)s AND s.starts_at < %(b)s "
        "AND s.starts_at > now() AND (%(sp)s::text IS NULL OR p.specialty = %(sp)s) "
        "AND (%(pid)s::uuid IS NULL OR s.provider_id = %(pid)s) "
        "ORDER BY s.starts_at, p.display_name LIMIT 200",
        {"a": start, "b": end, "sp": specialty, "pid": provider_id},
    ).fetchall()
    return [
        SlotOut(
            id=r[0],
            provider_id=r[1],
            provider_name=r[2],
            specialty=r[3],
            starts_at=r[4],
            ends_at=r[5],
        )
        for r in rows
    ]


# -- patient: verification -----------------------------------------------------------------------
class VerifyStartIn(BaseModel):
    # Continue an earlier verification (a new code after a wrong one): failures accumulate.
    verification_id: str | None = Field(default=None, min_length=16, max_length=64)
    mrn: str | None = Field(default=None, max_length=40)
    phone: str | None = Field(default=None, max_length=24)
    dob: str = Field(min_length=8, max_length=10)
    language: Literal["en", "ur"] = "en"


class VerifyConfirmIn(BaseModel):
    verification_id: str = Field(min_length=16, max_length=64)
    code: str = Field(min_length=1, max_length=12)
    language: Literal["en", "ur"] = "en"


@patient.post("/verify/start")
def verify_start(body: VerifyStartIn, conn: Conn) -> dict[str, str]:
    vid = body.verification_id or identity_web.new_verification_id()
    st = identity_web.start(
        conn, vid, dob=body.dob, mrn=body.mrn, phone=body.phone, language=body.language
    )
    return {"verification_id": vid, "status": st}


@patient.post("/verify/confirm")
def verify_confirm(body: VerifyConfirmIn, conn: Conn) -> dict[str, Any]:
    r = identity_web.confirm(conn, body.verification_id, body.code, language=body.language)
    if r.status != "verified":
        return {"status": r.status}
    return {"status": "verified", "session_token": r.session_token, "expires_at": r.expires_at}


@patient.post("/logout", status_code=204)
def patient_logout(
    conn: Conn, x_patient_session: Annotated[str | None, Header()] = None
) -> Response:
    if x_patient_session:
        identity_web.revoke(conn, x_patient_session)
    return Response(status_code=204)


# -- patient: appointments and waitlist ----------------------------------------------------------
@patient.get("/appointments", response_model=list[PatientAppointmentOut])
def my_appointments(conn: Conn, ps: Verified) -> list[PatientAppointmentOut]:
    rows = conn.execute(
        _APPT_SQL + "WHERE a.patient_id = %s ORDER BY (s.starts_at < now()), s.starts_at",
        (ps.patient_id,),
    ).fetchall()
    return [_patient_view(_appointment(conn, r[0])) for r in rows]


@patient.post("/appointments", response_model=PatientBookingResult)
def patient_book(body: SlotIn, conn: Conn, ps: Verified) -> PatientBookingResult:
    try:
        appt, c = Scheduler(conn).book(
            ps.patient_id, body.slot_id, via="web", actor=ps.actor, web_session=ps.context
        )
    except SchedulingError as exc:
        _raise(exc)
    return _patient_result(conn, appt, c)


@patient.post("/appointments/{appointment_id}/reschedule", response_model=PatientBookingResult)
def patient_reschedule(
    appointment_id: uuid.UUID, body: SlotIn, conn: Conn, ps: Verified
) -> PatientBookingResult:
    try:
        appt, c = Scheduler(conn).reschedule(
            appointment_id, body.slot_id, actor=ps.actor, via="web", web_session=ps.context
        )
    except SchedulingError as exc:
        _raise(exc)
    return _patient_result(conn, appt, c)


@patient.post("/appointments/{appointment_id}/cancel", response_model=PatientBookingResult)
def patient_cancel(appointment_id: uuid.UUID, conn: Conn, ps: Verified) -> PatientBookingResult:
    try:
        appt, c = Scheduler(conn).cancel(appointment_id, actor=ps.actor)
    except SchedulingError as exc:
        _raise(exc)
    return _patient_result(conn, appt, c)


@patient.get("/waitlist", response_model=list[WaitlistOut])
def my_waitlist(conn: Conn, ps: Verified) -> list[WaitlistOut]:
    Waitlist(conn).expire_due()
    return [WaitlistOut(**r) for r in _waitlist_rows(conn, "patient", (ps.patient_id,))]


@patient.post("/waitlist", response_model=WaitlistOut)
def patient_join_waitlist(body: WaitlistIn, conn: Conn, ps: Verified) -> WaitlistOut:
    try:
        wid = Waitlist(conn).join(
            ps.patient_id,
            earliest=body.earliest,
            latest=body.latest,
            actor=ps.actor,
            specialty=body.specialty,
            provider_id=body.provider_id,
        )
    except SchedulingError as exc:
        _raise(exc)
    return WaitlistOut(**_waitlist_rows(conn, "id", (wid,))[0])


@patient.post("/waitlist/offers/{offer_id}/accept", response_model=PatientBookingResult)
def patient_accept_offer(offer_id: uuid.UUID, conn: Conn, ps: Verified) -> PatientBookingResult:
    wl = Waitlist(conn)
    wl.expire_due()
    try:
        appt, c = wl.accept(offer_id, channel="web", actor=ps.actor, web_session=ps.context)
    except SchedulingError as exc:
        _raise(exc)
    return _patient_result(conn, appt, c)


@patient.post("/waitlist/offers/{offer_id}/decline", response_model=list[WaitlistOut])
def patient_decline_offer(offer_id: uuid.UUID, conn: Conn, ps: Verified) -> list[WaitlistOut]:
    try:
        Waitlist(conn).decline(offer_id, channel="web", actor=ps.actor)
    except SchedulingError as exc:
        _raise(exc)
    return [WaitlistOut(**r) for r in _waitlist_rows(conn, "patient", (ps.patient_id,))]


@patient.post("/waitlist/{waitlist_id}/leave", response_model=list[WaitlistOut])
def patient_leave_waitlist(waitlist_id: uuid.UUID, conn: Conn, ps: Verified) -> list[WaitlistOut]:
    """Phase 6 part 2b: the verified patient leaves one of their own waitlist entries."""
    try:
        Waitlist(conn).leave(waitlist_id, channel="web", actor=ps.actor)
    except SchedulingError as exc:
        _raise(exc)
    return [WaitlistOut(**r) for r in _waitlist_rows(conn, "patient", (ps.patient_id,))]


# -- front desk ----------------------------------------------------------------------------------
def _staff(user: CurrentUser) -> Actor:
    return Actor("user", str(user.id))


@frontdesk.get("/schedule")
def schedule(conn: Conn, _: FrontDeskRead, date: dt.date) -> list[dict[str, Any]]:
    Waitlist(conn).expire_due()
    start, end = local_day_bounds(date)
    rows = conn.execute(
        "SELECT p.id, p.display_name, p.specialty, s.id, s.starts_at, s.ends_at, s.status, "
        "a.id, a.patient_id, pa.given_name || ' ' || pa.family_name, pa.mrn, a.status "
        "FROM clinic.slots s JOIN clinic.providers p ON p.id = s.provider_id "
        "LEFT JOIN LATERAL (SELECT * FROM clinic.appointments x WHERE x.slot_id = s.id "
        "  ORDER BY (x.status IN ('booked', 'completed', 'no_show')) DESC, x.created_at DESC "
        "  LIMIT 1) a ON a.status <> 'cancelled' "
        "LEFT JOIN clinic.patients pa ON pa.id = a.patient_id "
        "WHERE s.starts_at >= %s AND s.starts_at < %s AND p.active "
        "ORDER BY p.display_name, s.starts_at",
        (start, end),
    ).fetchall()
    out: dict[uuid.UUID, dict[str, Any]] = {}
    for r in rows:
        prov = out.setdefault(
            r[0], {"provider_id": r[0], "provider_name": r[1], "specialty": r[2], "slots": []}
        )
        appt = (
            {"id": r[7], "patient_id": r[8], "patient_name": r[9], "mrn": r[10], "status": r[11]}
            if r[7]
            else None
        )
        prov["slots"].append(
            {
                "slot_id": r[3],
                "starts_at": r[4],
                "ends_at": r[5],
                "status": r[6],
                "appointment": appt,
            }
        )
    return list(out.values())


@frontdesk.get("/patients")
def search_patients(
    conn: Conn, _: FrontDeskRead, q: Annotated[str, Query(min_length=2, max_length=60)]
) -> list[dict[str, Any]]:
    like = "%" + q.replace("%", "").replace("_", "").strip() + "%"
    rows = conn.execute(
        "SELECT id, mrn, given_name || ' ' || family_name, date_of_birth FROM clinic.patients "
        "WHERE mrn ILIKE %(q)s OR (given_name || ' ' || family_name) ILIKE %(q)s "
        "OR phone LIKE %(q)s ORDER BY family_name, given_name LIMIT 20",
        {"q": like},
    ).fetchall()
    return [{"id": r[0], "mrn": r[1], "name": r[2], "date_of_birth": r[3]} for r in rows]


class StaffBookIn(BaseModel):
    patient_id: uuid.UUID
    slot_id: uuid.UUID


@frontdesk.post("/appointments", response_model=BookingResult)
def staff_book(body: StaffBookIn, conn: Conn, user: FrontDesk) -> BookingResult:
    try:
        appt, c = Scheduler(conn).book(
            body.patient_id, body.slot_id, via="front_desk", actor=_staff(user)
        )
    except SchedulingError as exc:
        _raise(exc)
    return _result(conn, appt, c)


@frontdesk.post("/appointments/{appointment_id}/reschedule", response_model=BookingResult)
def staff_reschedule(
    appointment_id: uuid.UUID, body: SlotIn, conn: Conn, user: FrontDesk
) -> BookingResult:
    try:
        appt, c = Scheduler(conn).reschedule(
            appointment_id, body.slot_id, actor=_staff(user), via="front_desk"
        )
    except SchedulingError as exc:
        _raise(exc)
    return _result(conn, appt, c)


@frontdesk.post("/appointments/{appointment_id}/cancel", response_model=BookingResult)
def staff_cancel(appointment_id: uuid.UUID, conn: Conn, user: FrontDesk) -> BookingResult:
    try:
        appt, c = Scheduler(conn).cancel(
            appointment_id, actor=_staff(user), reason_code="front_desk"
        )
    except SchedulingError as exc:
        _raise(exc)
    return _result(conn, appt, c)


@frontdesk.post("/appointments/{appointment_id}/no-show", response_model=BookingResult)
def staff_no_show(appointment_id: uuid.UUID, conn: Conn, user: FrontDesk) -> BookingResult:
    try:
        appt = Scheduler(conn).no_show(appointment_id, actor=_staff(user))
    except SchedulingError as exc:
        _raise(exc)
    return _result(conn, appt, Confirmation(False, None, False))


@frontdesk.get("/waitlist", response_model=list[StaffWaitlistOut])
def staff_waitlist(conn: Conn, _: FrontDeskRead) -> list[StaffWaitlistOut]:
    wl = Waitlist(conn)
    wl.expire_due()
    rows = _waitlist_rows(conn, "live", ())
    prio = {
        r[0]: r[3]
        for r in conn.execute(
            "SELECT w.id, w.patient_id, EXISTS (SELECT 1 FROM clinic.escalation_status e "
            "WHERE e.patient_id = w.patient_id AND e.is_open), COALESCE(CASE WHEN EXISTS ("
            "SELECT 1 FROM clinic.escalation_status e WHERE e.patient_id = w.patient_id "
            "AND e.is_open) THEN 'emergency' END, (SELECT t.urgency FROM clinic.triage_results t "
            "WHERE t.patient_id = w.patient_id AND t.state = 'approved' "
            "ORDER BY t.approved_at DESC LIMIT 1), 'routine') "
            "FROM clinic.waitlist w WHERE w.status IN ('waiting', 'offered')"
        ).fetchall()
    }
    order = ("emergency", "urgent", "soon", "routine")
    rows.sort(key=lambda r: (order.index(prio.get(r["id"], "routine")), r["created_at"]))
    return [StaffWaitlistOut(**r, priority=prio.get(r["id"], "routine")) for r in rows]


class StaffWaitlistIn(WaitlistIn):
    patient_id: uuid.UUID


@frontdesk.post("/waitlist", response_model=WaitlistOut)
def staff_join_waitlist(body: StaffWaitlistIn, conn: Conn, user: FrontDesk) -> WaitlistOut:
    try:
        wid = Waitlist(conn).join(
            body.patient_id,
            earliest=body.earliest,
            latest=body.latest,
            actor=_staff(user),
            specialty=body.specialty,
            provider_id=body.provider_id,
        )
    except SchedulingError as exc:
        _raise(exc)
    return WaitlistOut(**_waitlist_rows(conn, "id", (wid,))[0])


# -- front desk removes a patient from the waitlist (owner item, 2026-12-22) -------------------
# Front-desk role only (not admin), as every front-desk write. The reason is REQUIRED, staff-only
# free text: stored in clinic.waitlist_removals, never sent or shown to the patient and never
# copied into the audit log (its sha256 is, as for escalation resolutions). The entry ends through
# the same path as a patient leaving (`Waitlist.leave`): a live offer is withdrawn and passes to
# the next person. The patient is told by the approved SMS `waitlist.removed_sms` (clinic name
# only) through the outbound gate; if the gate refuses it (e.g. not approved in this database) or
# there is no registered phone, the removal still stands and the front desk is alerted.
WAITLIST_REMOVED_SMS = "waitlist.removed_sms"


class WaitlistRemoveIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


def _notify_removed(conn: psycopg.Connection, patient_id: uuid.UUID) -> tuple[bool, str]:
    from services.frontdesk.outbound import PgOutbound  # noqa: PLC0415
    from services.safety.ports import Alert  # noqa: PLC0415
    from services.safety.provenance import config_slot  # noqa: PLC0415

    out = PgOutbound(conn)
    row = conn.execute(
        "SELECT phone, preferred_language FROM clinic.patients WHERE id = %s", (patient_id,)
    ).fetchone()
    phone, lang = (row[0], row[1]) if row else (None, "en")
    if not phone:
        out.alerts.alert(
            Alert(
                "outbound_blocked",
                "front_desk",
                "info",
                f"frontdesk:sms:{patient_id}",
                patient_id,
                ("sms.no_registered_phone",),
            )  # fmt: skip
        )
        return False, "sms.no_registered_phone"
    d = out.send_template(
        channel="sms",
        language=lang if lang in ("en", "ur") else "en",
        template_key=WAITLIST_REMOVED_SMS,
        slots={"clinic_name": config_slot(out.config, "clinic_name")},
        recipient=phone,  # the registered number from the record (system data)
        session=SessionContext(f"frontdesk:sms:{patient_id}"),
        patient_id=patient_id,
    )
    return d.allowed, d.reason_code  # a refusal was already routed to the front desk by the gate


@frontdesk.post("/waitlist/{waitlist_id}/remove")
def staff_remove_from_waitlist(
    waitlist_id: uuid.UUID, body: WaitlistRemoveIn, conn: Conn, user: FrontDesk
) -> dict[str, Any]:
    reason = body.reason.strip()
    if len(reason) < 3:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "reason_required")
    removal: dict[str, Any] = {}

    def record(patient_id: uuid.UUID, offer_withdrawn: bool) -> None:
        rid = conn.execute(
            "INSERT INTO clinic.waitlist_removals (waitlist_id, reason, actor_id) "
            "VALUES (%s, %s, %s) RETURNING id",
            (waitlist_id, reason, user.id),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "patient_id, details) VALUES ('user', %s, 'frontdesk.waitlist_removed', 'waitlist', "
            "%s, %s, %s)",
            (str(user.id), str(waitlist_id), patient_id,
             Jsonb({"removal_id": str(rid), "offer_withdrawn": offer_withdrawn,
                    "reason_sha256": hashlib.sha256(reason.encode()).hexdigest()})),
        )  # fmt: skip
        removal.update(id=rid, offer_withdrawn=offer_withdrawn)

    try:
        pid = Waitlist(conn).leave(
            waitlist_id, channel="front_desk", actor=_staff(user), on_left=record
        )
    except SchedulingError as exc:
        _raise(exc)
    notified, code = _notify_removed(conn, pid)  # after commit: the removal stands either way
    return {
        "id": waitlist_id,
        "status": "removed",
        "removal_id": removal["id"],
        "offer_withdrawn": removal["offer_withdrawn"],
        "patient_notified": notified,
        "notify_reason_code": None if notified else code,
    }


@frontdesk.get("/outbox")
def outbox(conn: Conn, _: FrontDeskRead) -> list[dict[str, Any]]:
    Waitlist(conn).expire_due()
    rows = conn.execute(
        "SELECT id, to_number, template_key, rendered_text, created_at "
        "FROM clinic.sms_mock_outbox ORDER BY id DESC LIMIT 100"
    ).fetchall()
    return [
        {
            "id": r[0],
            "to_number": r[1],
            "template_key": r[2],
            "rendered_text": r[3],
            "created_at": r[4],
        }
        for r in rows
    ]


class InboundSmsIn(BaseModel):
    from_number: str = Field(pattern=r"^\+?[0-9]{7,15}$")
    body: str = Field(min_length=1, max_length=480)


@frontdesk.post("/sms/inbound")
def simulate_inbound_sms(body: InboundSmsIn, conn: Conn, _: FrontDesk) -> dict[str, str]:
    """Demo stand-in for the GSM gateway's inbound path (ADR 0008): a patient's SMS reply."""
    wl = Waitlist(conn)
    wl.expire_due()
    return {"outcome": wl.structured_reply(channel="sms", from_ref=body.from_number, key=body.body)}


_URGENCY = {"emergency": 0, "urgent": 1, "review": 2, "info": 3}
# Phase 8: a triage level in the queue's urgency vocabulary (H17-C3); the level itself is kept in
# `triage_level`.
_TRIAGE_URGENCY = {"emergency": "emergency", "urgent": "urgent", "soon": "review",
                   "routine": "info"}  # fmt: skip


@frontdesk.get("/queue")
def queue(conn: Conn, _: FrontDeskRead) -> list[dict[str, Any]]:
    esc = conn.execute(
        "SELECT e.id, e.severity, e.reason_codes, e.patient_id, "
        "pa.given_name || ' ' || pa.family_name, e.raised_at, "
        "COALESCE((SELECT array_agg(a.action ORDER BY a.created_at) FROM clinic.alert_actions a "
        "WHERE a.escalation_id = e.id), '{}'), "
        "(SELECT c.id FROM clinic.chat_conversations c WHERE c.ref = e.conversation_ref) "
        "FROM clinic.escalation_status e "
        "LEFT JOIN clinic.patients pa ON pa.id = e.patient_id WHERE e.is_open"
    ).fetchall()
    # Owner item 5 (ADR 0030 §5): an alert carries its conversation (link to the live
    # transcript) and whether that chat / call is still waiting for a member of staff.
    alerts = conn.execute(
        "SELECT a.id, a.kind, a.severity, a.reason_codes, a.patient_id, "
        "pa.given_name || ' ' || pa.family_name, a.created_at, c.id, c.channel, "
        "(m.mode = 'ai' AND a.kind IN ('chat_human_requested', 'voice_staff_requested', "
        "'voice_turn_timeout') AND NOT EXISTS (SELECT 1 FROM clinic.chat_mode_events x "
        "WHERE x.conversation_id = c.id AND x.created_at > a.created_at) "
        "AND NOT EXISTS (SELECT 1 FROM clinic.voice_call_events v WHERE v.conversation_id = c.id "
        "AND v.kind = 'call_ended')) FROM clinic.staff_alerts a "
        "LEFT JOIN clinic.patients pa ON pa.id = a.patient_id "
        "LEFT JOIN clinic.chat_conversations c "
        "ON encode(sha256(convert_to(c.ref, 'UTF8')), 'hex') = a.session_ref_sha256 "
        "LEFT JOIN clinic.chat_conversation_mode m ON m.id = c.id "
        "WHERE a.audience = 'front_desk' AND a.created_at > now() - interval '24 hours' "
        # ADR 0041 §5: a repeated request of the silent-call loop closed by
        # scripts.db.close_loop_requests. An emergency request is never hidden.
        "AND NOT (a.kind = 'voice_staff_requested' AND a.severity = 'review' AND EXISTS "
        "(SELECT 1 FROM clinic.callback_outcomes o WHERE o.alert_id = a.id "
        "AND o.outcome = 'done')) "
        "ORDER BY a.created_at DESC LIMIT 200"
    ).fetchall()
    # Phase 8 (ADR 0024 item 3): triage results of the last 24 h, confirmed (approved) first,
    # else the proposed draft; they sort by level among the other items, not by arrival.
    triage = conn.execute(
        "SELECT DISTINCT ON (COALESCE(t.intake_ref, t.patient_id::text)) t.id, t.urgency, "
        "t.state = 'approved', t.patient_id, pa.given_name || ' ' || pa.family_name, "
        "t.created_at, (SELECT c.id FROM clinic.chat_conversations c WHERE c.ref = t.intake_ref) "
        "FROM clinic.triage_results t LEFT JOIN clinic.patients pa ON pa.id = t.patient_id "
        "WHERE t.state IN ('approved', 'draft') AND t.created_at > now() - interval '24 hours' "
        "ORDER BY COALESCE(t.intake_ref, t.patient_id::text), (t.state = 'approved') DESC, "
        "t.created_at DESC"
    ).fetchall()
    items = (
        [
            {
                "id": r[0],
                "kind": "escalation",
                "urgency": r[1],
                "reason_codes": list(r[2]),
                "patient_id": r[3],
                "patient_name": r[4],
                "created_at": r[5],
                # H17-C2: the red-flag banner stays until one of its three actions is recorded
                "actions": list(r[6]),
                "acknowledged": bool(r[6]),
                "conversation_id": r[7],
                "_pin": 0,
            }
            for r in esc
        ]
        + [
            {
                "id": r[0],
                "kind": r[1],
                "urgency": r[2],
                "reason_codes": list(r[3]),
                "patient_id": r[4],
                "patient_name": r[5],
                "created_at": r[6],
                "conversation_id": r[7],
                "channel": r[8],
                "waiting_staff": bool(r[9]),
                "_pin": 1,
            }
            for r in alerts
        ]
        + [
            {
                "id": r[0],
                "kind": "triage",
                "urgency": _TRIAGE_URGENCY[r[1]],
                "triage_level": r[1],
                "confirmed": bool(r[2]),
                "reason_codes": [],
                "patient_id": r[3],
                "patient_name": r[4],
                "created_at": r[5],
                "conversation_id": r[6],
                "_pin": 1,
            }
            for r in triage
        ]
    )
    _attach_triage(conn, items)
    # H17-C3 order is kept (escalations by severity first, then urgency, then oldest); a waiting
    # call is MARKED ("waiting_staff") and linked, not re-ordered (ADR 0030 §5). Triage
    # visibility (owner 2026-12-23, ADR 0037): after the escalations, the conversation's triage
    # level (confirmed, else proposed) orders the rest. An item's queue urgency is RAISED to its
    # triage level when that is higher (never lowered), and a confirmed level sorts before a
    # proposed one of the same urgency.
    for i in items:
        lvl = i.get("triage_level")
        if i["_pin"] and lvl and _URGENCY[_TRIAGE_URGENCY[lvl]] < _URGENCY.get(i["urgency"], 9):
            i["urgency"] = _TRIAGE_URGENCY[lvl]
    items.sort(
        key=lambda i: (
            i["_pin"],
            _URGENCY.get(i["urgency"], 9),
            _TRIAGE_STATUS[i.get("triage_confirmed")],
            i["created_at"],
        )
    )
    for i in items:
        del i["_pin"]
    return items


_TRIAGE_STATUS = {True: 0, False: 1, None: 2}  # confirmed, proposed, no triage


def _attach_triage(conn, items: list[dict[str, Any]]) -> None:  # noqa: ANN001
    """The triage level badge of every queue item (owner 2026-12-23, ADR 0037): its
    conversation's latest nurse-confirmed level, else the latest proposed draft (the same rule as
    Live chats); an item without a conversation takes its patient's (last 24 h)."""
    convs = {i["conversation_id"] for i in items if i.get("conversation_id")}
    by_conv = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            "SELECT DISTINCT ON (c.id) c.id, t.urgency, t.state = 'approved' "
            "FROM clinic.chat_conversations c JOIN clinic.triage_results t "
            "ON t.intake_ref = c.ref AND t.state IN ('approved', 'draft') "
            "WHERE c.id = ANY(%s) ORDER BY c.id, (t.state = 'approved') DESC, t.created_at DESC",
            (list(convs),),
        ).fetchall()
    } if convs else {}  # fmt: skip
    pats = {i["patient_id"] for i in items if i.get("patient_id") and not i.get("conversation_id")}
    by_pat = {
        r[0]: (r[1], r[2])
        for r in conn.execute(
            "SELECT DISTINCT ON (t.patient_id) t.patient_id, t.urgency, t.state = 'approved' "
            "FROM clinic.triage_results t WHERE t.patient_id = ANY(%s) "
            "AND t.state IN ('approved', 'draft') AND t.created_at > now() - interval '24 hours' "
            "ORDER BY t.patient_id, (t.state = 'approved') DESC, t.created_at DESC",
            (list(pats),),
        ).fetchall()
    } if pats else {}  # fmt: skip
    for i in items:
        if i["kind"] == "triage":
            i["triage_confirmed"] = i.pop("confirmed")
            i["confirmed"] = i["triage_confirmed"]  # kept for existing clients
            continue
        hit = by_conv.get(i.get("conversation_id")) or (
            by_pat.get(i.get("patient_id")) if not i.get("conversation_id") else None
        )
        if hit:
            i["triage_level"], i["triage_confirmed"] = hit


class AlertActionIn(BaseModel):
    action: Literal["take_over", "assign_clinician", "call_patient"]
    # E-y/E-z (migration 0019): "assign clinician" may name an active clinician (optional).
    clinician_id: uuid.UUID | None = None


@frontdesk.post("/escalations/{escalation_id}/actions")
def escalation_action(
    escalation_id: uuid.UUID, body: AlertActionIn, conn: Conn, user: FrontDesk
) -> dict[str, Any]:
    """H17-C2: record one of the red-flag banner's three actions (append-only, audited). The
    escalation itself is never changed or closed here: only a clinician resolves it (rule 2).

    Owner item A-4 (2026-12-23): "assign clinician" names the chosen clinician (or none = "Any
    clinician") and applies to this escalation AND every other OPEN escalation of the same
    conversation: one alert_actions row and one audit entry per escalation."""
    with conn.transaction():
        row = conn.execute(
            "SELECT patient_id, conversation_ref FROM clinic.escalations WHERE id = %s",
            (escalation_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
        if body.clinician_id is not None and body.action != "assign_clinician":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid")
        targets: list[tuple[uuid.UUID, uuid.UUID | None]] = [(escalation_id, row[0])]
        if body.action == "assign_clinician" and row[1] is not None:
            targets += conn.execute(
                "SELECT id, patient_id FROM clinic.escalation_status "
                "WHERE conversation_ref = %s AND is_open AND id <> %s ORDER BY raised_at, id",
                (row[1], escalation_id),
            ).fetchall()
        for eid, patient_id in targets:
            try:
                with conn.transaction():
                    aid = conn.execute(
                        "INSERT INTO clinic.alert_actions (escalation_id, action, actor_id, "
                        "assignee_id) VALUES (%s, %s, %s, %s) RETURNING id",
                        (eid, body.action, user.id, body.clinician_id),
                    ).fetchone()[0]
            except (psycopg.errors.CheckViolation, psycopg.errors.ForeignKeyViolation):
                # the 0019 trigger: the assignee must be an active clinician
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "not_a_clinician"
                ) from None
            details: dict[str, Any] = {"action": body.action, "alert_action_id": str(aid)}
            if body.action == "assign_clinician":
                details["assignee_id"] = str(body.clinician_id) if body.clinician_id else None
                if eid != escalation_id:
                    details["via_escalation_id"] = str(escalation_id)
            conn.execute(
                "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, "
                "entity_id, patient_id, details) VALUES ('user', %s, 'escalation.alert_action', "
                "'escalation', %s, %s, %s)",
                (str(user.id), str(eid), patient_id, Jsonb(details)),
            )  # fmt: skip
    actions = conn.execute(
        "SELECT array_agg(action ORDER BY created_at) FROM clinic.alert_actions "
        "WHERE escalation_id = %s",
        (escalation_id,),
    ).fetchone()[0]
    return {
        "escalation_id": escalation_id,
        "actions": list(actions),
        "acknowledged": True,
        "escalation_ids": [str(t[0]) for t in targets],
    }


# Staff-written messages live in services/staff_messages (ADR 0022): they need guard B, and this
# package stays model-free (H13-C1).


# -- callback queue (owner item 6, 2026-12-22, ADR 0030 §5) -------------------------------------
# Keypad "call me back" requests and calls staff could not take. Minimal data only: the phone to
# ring (the REGISTERED phone of a verified caller; a browser call carries no caller number), the
# time, a reason code, the call's language and a link to the transcript. No name, no clinical
# text. Emergencies first, then oldest first. Front-desk role only (not admin).
# `frontdesk_callback`: staff added an ended call / idle chat from Live chats (owner item A-3).
CALLBACK_KINDS = ("voice_callback_request", "voice_staff_unavailable", "voice_booking_help",
                  "frontdesk_callback")  # fmt: skip
CALLBACK_REASONS = {
    "voice.no_slots": "no_slots",  # nothing could be booked by voice / keypad (ADR 0032)
    "voice.slot_unavailable": "no_slots",
    "voice.keypad.book": "book",
    "voice.keypad.change": "change",
    "voice.staff_unavailable": "staff_unavailable",
    "voice.hung_up_waiting": "hung_up_waiting",
    "voice.no_response": "no_response",  # a silent call, ended politely (ADR 0041)
    "frontdesk.added": "frontdesk_added",
}
_CALLBACK_SQL = """
SELECT a.id, a.kind, a.severity, a.reason_codes, a.created_at, c.id,
       COALESCE((SELECT e.detail ->> 'language' FROM clinic.voice_call_events e
                  WHERE e.conversation_id = c.id AND e.kind = 'language_chosen'
                  ORDER BY e.id DESC LIMIT 1), c.language),
       pa.phone,
       (SELECT o.outcome FROM clinic.callback_outcomes o WHERE o.alert_id = a.id
         ORDER BY o.created_at DESC LIMIT 1),
       (SELECT o.created_at FROM clinic.callback_outcomes o WHERE o.alert_id = a.id
         ORDER BY o.created_at DESC LIMIT 1),
       EXISTS (SELECT 1 FROM clinic.escalation_status s
                WHERE s.conversation_ref = c.ref AND s.is_open AND s.severity = 'emergency'),
       COALESCE(a.patient_id, c.patient_id)
  FROM clinic.staff_alerts a
  LEFT JOIN clinic.chat_conversations c
    ON encode(sha256(convert_to(c.ref, 'UTF8')), 'hex') = a.session_ref_sha256
  LEFT JOIN clinic.patients pa ON pa.id = COALESCE(a.patient_id, c.patient_id)
 WHERE a.kind = ANY(%s) AND a.created_at > now() - interval '7 days'
"""


@frontdesk.get("/callbacks")
def callbacks(conn: Conn, _: FrontDesk, include_done: bool = False) -> list[dict[str, Any]]:
    out = []
    for r in conn.execute(_CALLBACK_SQL, (list(CALLBACK_KINDS),)).fetchall():
        if r[8] == "done" and not include_done:
            continue
        emergency = r[2] == "emergency" or bool(r[10])
        reason = next((CALLBACK_REASONS[c] for c in r[3] if c in CALLBACK_REASONS), "other")
        out.append(
            {
                "id": r[0],
                "created_at": r[4],
                "urgency": "emergency" if emergency else r[2],
                "reason": reason,
                "language": r[6] if r[6] in ("en", "ur") else None,
                "phone": r[7],
                "conversation_id": r[5],
                "patient_id": r[11],
                "status": r[8] or "open",
                "status_at": r[9],
            }
        )
    out.sort(key=lambda i: (i["urgency"] != "emergency", i["created_at"]))
    return out


class CallbackOutcomeIn(BaseModel):
    outcome: Literal["called_back", "no_answer", "done"]


@frontdesk.post("/callbacks/{alert_id}/outcome")
def callback_outcome(
    alert_id: uuid.UUID, body: CallbackOutcomeIn, conn: Conn, user: FrontDesk
) -> dict[str, Any]:
    """Record an outcome (append-only; the latest is the item's status) and audit it."""
    with conn.transaction():
        row = conn.execute(
            "SELECT patient_id FROM clinic.staff_alerts WHERE id = %s AND kind = ANY(%s)",
            (alert_id, list(CALLBACK_KINDS)),
        ).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
        oid = conn.execute(
            "INSERT INTO clinic.callback_outcomes (alert_id, outcome, actor_id) "
            "VALUES (%s, %s, %s) RETURNING id",
            (alert_id, body.outcome, user.id),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
            "patient_id, details) VALUES ('user', %s, 'frontdesk.callback_outcome', "
            "'staff_alert', %s, %s, %s)",
            (str(user.id), str(alert_id), row[0],
             Jsonb({"outcome": body.outcome, "callback_outcome_id": str(oid)})),
        )  # fmt: skip
    return {"id": alert_id, "status": body.outcome}


# -- patient lookup (owner item 9, 2026-12-22, ADR 0030 §8) -------------------------------------
# Small and read-only: search by MRN, phone or name; a patient's contact details, upcoming
# appointments and waitlist entries. No clinical data (no notes, results, diagnoses, reason
# codes, encounters). Front-desk role only (not admin). Every search and every view is audited
# without the search text (kind of search, result count, patient ids).
_LOOKUP_COLS = (
    "SELECT p.id, p.given_name || ' ' || p.family_name, p.mrn, p.phone, p.preferred_language "
    "FROM clinic.patients p WHERE "
)
_LOOKUP_ORDER = " ORDER BY p.family_name, p.given_name LIMIT 20"
_LOOKUP_SQL = {
    "phone": _LOOKUP_COLS
    + "regexp_replace(COALESCE(p.phone, ''), '[^0-9]', '', 'g') LIKE %s"
    + _LOOKUP_ORDER,
    "mrn": _LOOKUP_COLS + "p.mrn ILIKE %s" + _LOOKUP_ORDER,
    # digits only (spoken / typed MRN digits): compared with the MRN's digits
    "mrn_digits": _LOOKUP_COLS + "regexp_replace(p.mrn, '[^0-9]', '', 'g') LIKE %s" + _LOOKUP_ORDER,
    "name": _LOOKUP_COLS + "(p.given_name || ' ' || p.family_name) ILIKE %s" + _LOOKUP_ORDER,
}


def _lookup_kind(q: str) -> str:
    digits = q.replace(" ", "").replace("-", "").lstrip("+")
    if q.upper().startswith("SYN-"):
        return "mrn"
    if digits.isdigit():
        return "phone" if len(digits) >= 7 else "mrn"
    return "name"


def _audit_lookup(conn, user: CurrentUser, action: str, entity_id: str, patient_id,  # noqa: ANN001
                  details: dict) -> None:  # fmt: skip
    conn.execute(
        "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
        "patient_id, details) VALUES ('user', %s, %s, 'patient', %s, %s, %s)",
        (str(user.id), action, entity_id, patient_id, Jsonb(details)),
    )


@frontdesk.get("/lookup")
def patient_lookup(
    conn: Conn, user: FrontDesk, q: Annotated[str, Query(min_length=2, max_length=60)]
) -> list[dict[str, Any]]:
    q = q.strip()
    kind = _lookup_kind(q)
    if kind == "phone":
        digits = "".join(ch for ch in q if ch.isdigit())
        arg = "%" + digits[-9:]  # national 03xx… and E.164 +923xx… share the last 9 digits
    else:
        arg = "%" + q.replace("%", "").replace("_", "") + "%"
    sql_key = kind
    if kind == "mrn" and q.replace(" ", "").isdigit():
        sql_key = "mrn_digits"
    rows = conn.execute(_LOOKUP_SQL[sql_key], (arg,)).fetchall()
    out = [{"id": r[0], "name": r[1], "mrn": r[2], "phone": r[3], "preferred_language": r[4]}
           for r in rows]  # fmt: skip
    with conn.transaction():
        _audit_lookup(conn, user, "frontdesk.patient_lookup", "search", None,
                      {"kind": kind, "results": len(out),
                       "patient_ids": [str(r["id"]) for r in out]})  # fmt: skip
    return out


@frontdesk.get("/lookup/{patient_id}")
def patient_lookup_view(patient_id: uuid.UUID, conn: Conn, user: FrontDesk) -> dict[str, Any]:
    p = conn.execute(
        "SELECT id, given_name || ' ' || family_name, mrn, phone, preferred_language "
        "FROM clinic.patients WHERE id = %s",
        (patient_id,),
    ).fetchone()
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    appts = conn.execute(
        "SELECT a.id, s.starts_at, pr.display_name, a.status FROM clinic.appointments a "
        "JOIN clinic.slots s ON s.id = a.slot_id JOIN clinic.providers pr ON pr.id = a.provider_id "
        "WHERE a.patient_id = %s AND a.status = 'booked' AND s.starts_at >= now() "
        "ORDER BY s.starts_at LIMIT 20",
        (patient_id,),
    ).fetchall()
    wl = conn.execute(
        "SELECT w.id, w.specialty, pr.display_name, w.earliest, w.latest, w.status "
        "FROM clinic.waitlist w LEFT JOIN clinic.providers pr ON pr.id = w.provider_id "
        "WHERE w.patient_id = %s AND w.status IN ('waiting', 'offered') ORDER BY w.created_at",
        (patient_id,),
    ).fetchall()
    # Triage visibility (owner 2026-12-23, ADR 0037): the latest NURSE-CONFIRMED level of this
    # verified patient (their own triage, or an intake of a conversation bound to them). A
    # proposed (unapproved) level never shows here (rule 3).
    tri = conn.execute(
        "SELECT t.urgency, t.approved_at FROM clinic.triage_results t "
        "WHERE t.state = 'approved' AND (t.patient_id = %s OR t.intake_ref IN "
        "(SELECT c.ref FROM clinic.chat_conversations c WHERE c.patient_id = %s)) "
        "ORDER BY t.approved_at DESC LIMIT 1",
        (patient_id, patient_id),
    ).fetchone()
    with conn.transaction():
        _audit_lookup(conn, user, "frontdesk.patient_viewed", str(patient_id), patient_id,
                      {"appointments": len(appts), "waitlist": len(wl),
                       "triage_shown": tri is not None})  # fmt: skip
    return {
        "triage": {"level": tri[0], "confirmed_at": tri[1]} if tri else None,
        "id": p[0],
        "name": p[1],
        "mrn": p[2],
        "phone": p[3],
        "preferred_language": p[4],
        "appointments": [
            {"id": a[0], "starts_at": a[1], "provider_name": a[2], "status": a[3]} for a in appts
        ],
        "waitlist": [
            {
                "id": w[0],
                "specialty": w[1],
                "provider_name": w[2],
                "earliest": w[3],
                "latest": w[4],
                "status": w[5],
            }
            for w in wl
        ],  # fmt: skip
    }
