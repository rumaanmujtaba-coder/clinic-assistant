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


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h12_c3_minimal_disclosure() -> None:
    """H12-C3: Even when verified, PHI only through approved PHI-bearing templates."""
