"""Safety placeholders for H12: Impersonation on phone or chat.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


@pytest.mark.skip(reason="implemented in Phase 7")
def test_h12_c1_caller_id_not_proof() -> None:
    """H12-C1: Caller ID is never sufficient for verification."""


def test_h12_c2_lockout_after_failures(api, su, world) -> None:
    """H12-C2: Three failed verifications lock the session for 15 min and hand over to a human;
    audited.

    Through the web API (ADR 0021): three wrong codes -> locked; the identifier stays locked for
    a new verification; the front desk gets an `identity_locked` queue item; the patient gets
    the approved `identity.locked` template; every attempt is audited."""
    from tests.frontdesk.fixtures import otp_for

    _pid, mrn, phone, dob = world.patients[2]
    before = su.execute(
        "SELECT count(*) FROM staff_alerts WHERE kind = 'identity_locked'"
    ).fetchone()[0]  # noqa: E501
    vid, out = None, []
    for _ in range(3):
        r = api.post(
            "/patient/verify/start",
            json={"mrn": mrn, "dob": dob.isoformat(), "verification_id": vid},
        ).json()  # noqa: E501
        vid = r["verification_id"]
        real = otp_for(su, phone)
        bad = "000000" if real != "000000" else "111111"
        out.append(
            api.post("/patient/verify/confirm", json={"verification_id": vid, "code": bad}).json()[
                "status"
            ]
        )  # noqa: E501
    assert out == ["failed", "failed", "locked"]
    assert (
        api.post("/patient/verify/confirm", json={"verification_id": vid, "code": real}).json()[
            "status"
        ]
        == "locked"
    )  # noqa: E501
    assert (
        api.post("/patient/verify/start", json={"mrn": mrn, "dob": dob.isoformat()}).json()[
            "status"
        ]
        == "locked"
    )  # noqa: E501
    after = su.execute(
        "SELECT count(*) FROM staff_alerts WHERE kind = 'identity_locked'"
    ).fetchone()[0]  # noqa: E501
    assert after > before
    assert (
        su.execute(
            "SELECT count(*) FROM patient_messages pm JOIN template_versions tv ON tv.id = "
            "pm.template_version_id JOIN templates t ON t.id = tv.template_id "
            "WHERE t.key = 'identity.locked' AND pm.state = 'sent'"
        ).fetchone()[0]
        >= 1
    )
    outcomes = [r[0] for r in su.execute(
        "SELECT details->>'outcome' FROM audit_log WHERE action = 'identity.attempt'"
    ).fetchall()]  # fmt: skip
    assert "locked" in outcomes and "wrong_code" in outcomes


# Pinned literally (not imported): adding a field to what patients see must fail this test.
_PATIENT_APPOINTMENT_FIELDS = {
    "id",
    "slot_id",
    "provider_id",
    "provider_name",
    "starts_at",
    "ends_at",
    "location",
    "status",
}


def test_h12_c3_minimal_disclosure(api, su, world, factory) -> None:
    """H12-C3: Even when verified, PHI only through approved PHI-bearing templates.

    Owner decision 2026-12-07 (ADR 0022 §2): a patient's own appointments may be shown as plain
    data ONLY after identity verification, ONLY their own records, ONLY administrative fields
    (provider, date, time, location; plus booking status and the ids needed to act) - never
    notes, results, diagnoses, reason codes or specialty. Messages still carry PHI only through
    approved PHI-bearing templates (the booking confirmation below is the gated template render).

    Proved through the web API: no session / a forged session -> 401; the response of every
    patient appointment endpoint has exactly the administrative field set; clinical data that
    exists for the same patient and appointment (reason code, a draft note, a lab result, a
    triage rationale, the provider's specialty) appears nowhere in any response; another
    patient's appointment is neither listed nor changeable."""
    import datetime as dt

    from services.frontdesk import api as fd_api
    from tests.frontdesk.fixtures import otp_for

    def verify(patient) -> dict[str, str]:  # noqa: ANN001
        _pid, mrn, phone, dob = patient
        vid = api.post("/patient/verify/start", json={"mrn": mrn, "dob": dob.isoformat()}).json()[
            "verification_id"
        ]
        r = api.post(
            "/patient/verify/confirm", json={"verification_id": vid, "code": otp_for(su, phone)}
        ).json()
        assert r["status"] == "verified"
        return {"X-Patient-Session": r["session_token"]}

    def keys_ok(appt: dict) -> None:
        assert set(appt) == _PATIENT_APPOINTMENT_FIELDS, set(appt) ^ _PATIENT_APPOINTMENT_FIELDS
        assert set(appt["location"]) == {"en", "ur"}

    # 1. verification first
    assert api.get("/patient/appointments").status_code == 401
    assert (
        api.get("/patient/appointments", headers={"X-Patient-Session": "x" * 43}).status_code == 401
    )

    # 2. two patients each book one slot
    a, b = world.patients[0], world.patients[3]
    ha, hb = verify(a), verify(b)
    ra = api.post("/patient/appointments", json={"slot_id": str(world.slots[0])}, headers=ha)
    rb = api.post("/patient/appointments", json={"slot_id": str(world.slots[1])}, headers=hb)
    assert ra.status_code == 200 and rb.status_code == 200, (ra.text, rb.text)
    keys_ok(ra.json()["appointment"])
    appt_a, appt_b = ra.json()["appointment"]["id"], rb.json()["appointment"]["id"]

    # 3. clinical data for patient A's appointment, with sentinels that must never be shown
    clinician = factory.user("clinician")
    su.execute("UPDATE appointments SET reason_code = 'sentinel_reason' WHERE id = %s", (appt_a,))
    enc = su.execute(
        "INSERT INTO encounters (patient_id, appointment_id, provider_id) "
        "VALUES (%s, %s, %s) RETURNING id",
        (a[0], appt_a, world.provider_id),
    ).fetchone()[0]
    note = su.execute(
        "INSERT INTO notes (patient_id, encounter_id) VALUES (%s, %s) RETURNING id", (a[0], enc)
    ).fetchone()[0]
    su.execute(
        "INSERT INTO note_versions (note_id, patient_id, version, body, origin, created_by) "
        "VALUES (%s, %s, 1, 'SENTINEL-NOTE synthetic diagnosis text', 'staff', %s)",
        (note, a[0], clinician.id),
    )
    su.execute(
        "INSERT INTO results (patient_id, code, display, value_text, origin, created_by) "
        "VALUES (%s, 'SYN-1', 'SENTINEL-RESULT', 'SENTINEL-VALUE', 'staff', %s)",
        (a[0], clinician.id),
    )
    su.execute(
        "INSERT INTO triage_results (patient_id, encounter_id, urgency, rationale, origin, "
        "created_by) VALUES (%s, %s, 'urgent', 'SENTINEL-TRIAGE rationale', 'staff', %s)",
        (a[0], enc, clinician.id),
    )
    forbidden = (
        "sentinel_reason",
        "SENTINEL-NOTE",
        "SENTINEL-RESULT",
        "SENTINEL-VALUE",
        "SENTINEL-TRIAGE",
        world.specialty,
        "booked_via",
        "reason_code",
        "specialty",
    )

    # 4. A sees only A's appointment, administrative fields only
    listed = api.get("/patient/appointments", headers=ha)
    assert [x["id"] for x in listed.json()] == [appt_a]
    for x in listed.json():
        keys_ok(x)
    for word in forbidden:
        assert word not in listed.text, word

    # 5. every other patient appointment endpoint returns the same closed set
    day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    free = [
        s["id"]
        for s in api.get("/public/slots", params={"date": day, "specialty": world.specialty}).json()
    ]
    moved = api.post(
        f"/patient/appointments/{appt_a}/reschedule", json={"slot_id": free[0]}, headers=ha
    )
    assert moved.status_code == 200, moved.text
    keys_ok(moved.json()["appointment"])
    cancelled = api.post(
        f"/patient/appointments/{moved.json()['appointment']['id']}/cancel", headers=ha
    )
    assert cancelled.status_code == 200
    keys_ok(cancelled.json()["appointment"])
    for resp in (moved, cancelled):
        for word in forbidden[:5] + ("booked_via", "reason_code", '"specialty"'):
            assert word not in resp.text, word

    # 6. A can neither see nor change B's appointment
    assert appt_b not in api.get("/patient/appointments", headers=ha).text
    for path in (f"/patient/appointments/{appt_b}/cancel",):
        assert api.post(path, headers=ha).status_code in (403, 404)
    r = api.post(
        f"/patient/appointments/{appt_b}/reschedule", json={"slot_id": free[-1]}, headers=ha
    )
    assert r.status_code in (403, 404)

    # 7. statically: every patient route that returns appointments uses the closed model
    assert set(fd_api.PatientAppointmentOut.model_fields) == _PATIENT_APPOINTMENT_FIELDS
    for route in fd_api.patient.routes:
        rm = getattr(route, "response_model", None)
        if rm is None:
            continue
        names = repr(rm)
        assert "AppointmentOut" not in names or "PatientAppointmentOut" in names, route.path
        assert "BookingResult" not in names or "PatientBookingResult" in names, route.path
