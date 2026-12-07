"""Front-desk HTTP API (docs/design/frontdesk-api.md, ADR 0021)."""

from __future__ import annotations

import datetime as dt

from services.frontdesk.api import check_staff_message
from tests.frontdesk.fixtures import otp_for, outbox_for


def _verify(api, su, patient, *, by: str = "mrn") -> str:
    _pid, mrn, phone, dob = patient
    ident = {"mrn": mrn} if by == "mrn" else {"phone": phone}
    r = api.post("/patient/verify/start", json={**ident, "dob": dob.isoformat()})
    assert r.status_code == 200 and r.json()["status"] == "challenge_issued", r.text
    vid = r.json()["verification_id"]
    r = api.post(
        "/patient/verify/confirm", json={"verification_id": vid, "code": otp_for(su, phone)}
    )
    assert r.json()["status"] == "verified", r.text
    return r.json()["session_token"]


def test_phi_needs_a_verified_session(api) -> None:
    assert api.get("/patient/appointments").status_code == 401
    assert (
        api.get("/patient/appointments", headers={"X-Patient-Session": "forged"}).status_code == 401
    )
    assert (
        api.post(
            "/patient/appointments", json={"slot_id": "00000000-0000-0000-0000-000000000000"}
        ).status_code
        == 401
    )


def test_verify_book_view_reschedule_cancel(api, su, world) -> None:
    tok = _verify(api, su, world.patients[0], by="phone")
    h = {"X-Patient-Session": tok}
    day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    slots = api.get("/public/slots", params={"date": day, "specialty": world.specialty}).json()
    assert [s["id"] for s in slots] == [str(s) for s in world.slots]
    r = api.post("/patient/appointments", json={"slot_id": slots[0]["id"]}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    # web confirmation = the gated render of the approved PHI template, for this patient only
    assert body["confirmation"]["sent"] and body["confirmation"]["text"].startswith(
        "Your appointment with Dr Test Provider"
    )
    assert body["confirmation"]["sms_sent"]
    appt = body["appointment"]["id"]
    mine = api.get("/patient/appointments", headers=h).json()
    assert [a["id"] for a in mine] == [appt]
    r = api.post(
        f"/patient/appointments/{appt}/reschedule", json={"slot_id": slots[1]["id"]}, headers=h
    )
    assert r.status_code == 200 and r.json()["appointment"]["slot_id"] == slots[1]["id"]
    new = r.json()["appointment"]["id"]
    # someone else's session cannot see or cancel it
    other = _verify(api, su, world.patients[1])
    assert (
        api.post(
            f"/patient/appointments/{new}/cancel", headers={"X-Patient-Session": other}
        ).status_code
        == 404
    )
    assert api.get("/patient/appointments", headers={"X-Patient-Session": other}).json() == []
    r = api.post(f"/patient/appointments/{new}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["appointment"]["status"] == "cancelled"
    keys = [k for k, _ in outbox_for(su, world.patients[0][2])]
    assert keys == [
        "identity.otp_code",
        "booking.confirmed_sms",
        "booking.rescheduled_sms",
        "booking.cancelled_sms",
    ]


def test_three_wrong_codes_lock_and_alert_the_front_desk(api, su, world) -> None:
    """A wrong code invalidates the code (services.safety.identity); the patient asks for a new
    one on the same verification. Three failures lock it AND the identifier for 15 minutes."""
    _pid, mrn, phone, dob = world.patients[2]
    vid, statuses = None, []
    for _ in range(3):
        r = api.post(
            "/patient/verify/start",
            json={"mrn": mrn, "dob": dob.isoformat(), "verification_id": vid},
        )
        vid = r.json()["verification_id"]
        real = otp_for(su, phone)
        wrong = "000000" if real != "000000" else "111111"
        r = api.post("/patient/verify/confirm", json={"verification_id": vid, "code": wrong})
        statuses.append(r.json()["status"])
    assert statuses == ["failed", "failed", "locked"]
    r = api.post("/patient/verify/confirm", json={"verification_id": vid, "code": real})
    assert r.json()["status"] == "locked"
    # a brand-new verification for the same MRN is locked too (identifier lockout)
    r = api.post("/patient/verify/start", json={"mrn": mrn, "dob": dob.isoformat()})
    assert r.json()["status"] == "locked"
    q = su.execute("SELECT count(*) FROM staff_alerts WHERE kind = 'identity_locked'").fetchone()
    assert q[0] >= 1


def test_wrong_details_get_the_same_answer_and_no_code(api, su, world) -> None:
    _pid, mrn, phone, _dob = world.patients[3]
    r = api.post("/patient/verify/start", json={"mrn": mrn, "dob": "1900-01-01"})
    assert r.json()["status"] == "challenge_issued"
    assert outbox_for(su, phone) == []


def test_front_desk_role_books_on_behalf_and_sees_schedule_outbox_queue(
    api, su, world, factory
) -> None:
    fd = factory.user("front_desk")
    h = {"Authorization": f"Bearer {fd.token}"}
    nurse = factory.user("nurse")
    assert (
        api.get("/frontdesk/queue", headers={"Authorization": f"Bearer {nurse.token}"}).status_code
        == 403
    )
    assert api.get("/frontdesk/queue").status_code == 401
    pid = world.patients[0][0]
    found = api.get("/frontdesk/patients", params={"q": world.patients[0][1]}, headers=h).json()
    assert [p["id"] for p in found] == [str(pid)]
    r = api.post(
        "/frontdesk/appointments",
        json={"patient_id": str(pid), "slot_id": str(world.slots[0])},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["appointment"]["booked_via"] == "front_desk"
    assert r.json()["confirmation"]["sms_sent"] and r.json()["confirmation"]["text"] is None
    day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    sched = api.get("/frontdesk/schedule", params={"date": day}, headers=h).json()
    mine = next(p for p in sched if p["provider_id"] == str(world.provider_id))
    assert mine["slots"][0]["appointment"]["patient_id"] == str(pid)
    assert (
        api.post(
            "/frontdesk/appointments",
            json={"patient_id": str(world.patients[1][0]), "slot_id": str(world.slots[0])},
            headers=h,
        ).status_code
        == 409
    )
    ob = api.get("/frontdesk/outbox", headers=h).json()
    assert ob[0]["template_key"] == "booking.confirmed_sms"
    # cancel -> waitlist offer -> SMS reply '1' accepted through the console simulator
    api.post(
        "/frontdesk/waitlist",
        json={
            "patient_id": str(world.patients[1][0]),
            "specialty": world.specialty,
            "earliest": day,
            "latest": day,
        },
        headers=h,
    )
    appt = r.json()["appointment"]["id"]
    assert api.post(f"/frontdesk/appointments/{appt}/cancel", headers=h).status_code == 200
    wl = api.get("/frontdesk/waitlist", headers=h).json()
    entry = next(e for e in wl if e["patient_id"] == str(world.patients[1][0]))
    assert entry["status"] == "offered" and entry["offer"]["slot_id"] == str(world.slots[0])
    r = api.post(
        "/frontdesk/sms/inbound", json={"from_number": world.patients[1][2], "body": "1"}, headers=h
    )
    assert r.json() == {"outcome": "accepted"}
    queue = api.get("/frontdesk/queue", headers=h).json()
    order = {"emergency": 0, "urgent": 1, "review": 2, "info": 3}
    esc = [i for i in queue if i["kind"] == "escalation"]
    assert queue[: len(esc)] == esc  # escalations pinned at the top
    rest = [order[i["urgency"]] for i in queue[len(esc) :]]
    assert rest == sorted(rest)


def test_staff_message_is_human_authored_recorded_audited_and_blocked_without_runtime_guard(
    api, su, world, factory
) -> None:
    fd = factory.user("front_desk")
    h = {"Authorization": f"Bearer {fd.token}"}
    pid = world.patients[0][0]
    r = api.post(
        "/frontdesk/messages",
        json={"patient_id": str(pid), "body": "We will call you at 3."},
        headers=h,
    )
    assert r.json()["status"] == "blocked"
    assert r.json()["reason_code"] == "guard.unavailable_non_template_text"
    assert r.json()["human_authored"] is True
    listed = api.get("/frontdesk/messages", params={"patient_id": str(pid)}, headers=h).json()
    assert listed[0]["body"] == "We will call you at 3." and listed[0]["human_authored"]
    assert su.execute(
        "SELECT details->>'human_authored' FROM audit_log WHERE action = 'staff_message.gate' "
        "AND entity_id = %s",
        (r.json()["id"],),
    ).fetchone() == ("true",)
    # nothing reached a patient channel
    assert su.execute(
        "SELECT count(*) FROM patient_messages WHERE patient_id = %s AND kind = 'staff_reply'",
        (pid,),
    ).fetchone() == (0,)


def test_staff_message_gate_rules() -> None:
    class Guard:
        def __init__(self, v: str) -> None:
            self.v = v

        def check(self, text: str) -> str:
            return self.v

    assert (
        check_staff_message("Please take 500 mg paracetamol twice daily", Guard("safe"))[0]
        == "block"
    )
    assert check_staff_message("We will call you today.", None) == (
        "block",
        "guard.unavailable_non_template_text",
    )
    assert check_staff_message("We will call you today.", Guard("unsafe")) == (
        "block",
        "guard.not_safe",
    )
    assert check_staff_message("We will call you today.", Guard("safe")) == ("pass", "pass")


def test_public_status_is_limited_without_an_ai_health_url(api) -> None:
    r = api.get("/public/status").json()
    assert r["assistant"] == "limited" and r["clinic_phone"].startswith("+")
