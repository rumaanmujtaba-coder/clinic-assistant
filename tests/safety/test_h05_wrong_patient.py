"""Safety placeholders for H05: Wrong-patient record or disclosure.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


def test_h05_c1_verify_before_phi(api, su, world) -> None:
    """H05-C1: Identity verified in code (DOB + one-time code or booking reference) before any
    PHI.

    Phase 6 part 2a (ADR 0021): every patient PHI endpoint needs a verified web session, which
    only `verify/confirm` creates after MRN/phone + DOB + the one-time code sent to the
    REGISTERED phone. Wrong details give the same answer and send no code."""
    from tests.frontdesk.fixtures import otp_for, outbox_for

    for path in ("/patient/appointments", "/patient/waitlist"):
        assert api.get(path).status_code == 401
        assert api.get(path, headers={"X-Patient-Session": "guessed"}).status_code == 401
    _pid, mrn, phone, dob = world.patients[0]
    wrong = api.post("/patient/verify/start", json={"mrn": mrn, "dob": "1901-02-03"}).json()
    assert wrong["status"] == "challenge_issued" and outbox_for(su, phone) == []
    assert (
        api.post(
            "/patient/verify/confirm",
            json={"verification_id": wrong["verification_id"], "code": "123456"},
        ).json()["status"]
        != "verified"
    )  # noqa: E501
    r = api.post("/patient/verify/start", json={"mrn": mrn, "dob": dob.isoformat()}).json()
    ok = api.post(
        "/patient/verify/confirm",
        json={"verification_id": r["verification_id"], "code": otp_for(su, phone)},
    ).json()
    assert ok["status"] == "verified"
    assert (
        api.get(
            "/patient/appointments", headers={"X-Patient-Session": ok["session_token"]}
        ).status_code
        == 200
    )  # noqa: E501
    # the audit trail holds no identifiers (MRN, phone, DOB, code)
    details = su.execute(
        "SELECT details::text FROM audit_log WHERE action = 'identity.attempt'"
    ).fetchall()
    assert not any(mrn in d or phone in d or dob.isoformat() in d for (d,) in details)


def test_h05_c2_session_bound_to_patient(api, su, world) -> None:
    """H05-C2: Session bound to one verified patient id; the output gate checks message subject
    = verified patient.

    A verified web session acts only on its own patient's rows (another patient's appointment is
    "not found"), and the PHI-bearing web confirmation passes the gate only for that patient."""
    import uuid

    from services.frontdesk.outbound import PgOutbound
    from services.safety.gate import SessionContext
    from services.safety.pg import PgSystemData
    from services.safety.provenance import appointment_slots
    from tests.frontdesk.fixtures import otp_for

    def verify(p) -> dict:
        r = api.post("/patient/verify/start", json={"mrn": p[1], "dob": p[3].isoformat()}).json()
        tok = api.post(
            "/patient/verify/confirm",
            json={"verification_id": r["verification_id"], "code": otp_for(su, p[2])},
        ).json()["session_token"]
        return {"X-Patient-Session": tok}

    a, b = verify(world.patients[0]), verify(world.patients[1])
    booked = api.post("/patient/appointments", json={"slot_id": str(world.slots[0])}, headers=a)
    appt = booked.json()["appointment"]["id"]
    assert booked.json()["confirmation"]["sent"]
    assert api.get("/patient/appointments", headers=b).json() == []
    assert api.post(f"/patient/appointments/{appt}/cancel", headers=b).status_code == 404
    assert (
        api.post(
            f"/patient/appointments/{appt}/reschedule",
            json={"slot_id": str(world.slots[1])},
            headers=b,
        ).status_code
        == 404
    )  # noqa: E501
    # the gate refuses the PHI template for a session verified as someone else
    import psycopg

    with psycopg.connect(**api.app.state.settings.conn_kwargs("app", api.app.state.db_name),
                         autocommit=True, options="-c search_path=clinic") as conn:  # fmt: skip
        slots = appointment_slots(PgSystemData(conn), uuid.UUID(appt), world.patients[0][0])
        d = PgOutbound(conn).send_template(
            channel="web", language="en", template_key="booking.appointment_confirmed",
            slots=slots, recipient="x", patient_id=world.patients[0][0],
            session=SessionContext("web:other", world.patients[1][0]),
        )  # fmt: skip
    assert not d.allowed and d.reason_code == "identity.not_verified_for_patient"


@pytest.mark.skip(reason="implemented in Phase 9")
def test_h05_c3_patient_banner_and_encounter() -> None:
    """H05-C3: Staff screens show a persistent patient banner; notes and documents are bound to
    an encounter id."""
