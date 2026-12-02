"""Identity verification (services/safety/identity.py; H05-C1, H12-C2; ADR 0013 §8)."""

from __future__ import annotations

import re

import pytest

from services.safety.gate import SessionContext
from services.safety.identity import parse_dob
from services.safety.provenance import PatientText
from tests.safety_kit import OTHER, PATIENT, Kit


def _code(kit: Kit) -> str:
    ((_, to, text),) = kit.transports["sms"].sent[-1:]
    assert to == PATIENT.phone  # the REGISTERED number, never one the caller supplies
    return re.search(r"\b(\d{6})\b", text).group(1)


def test_mrn_dob_then_code_verifies_and_binds_the_session(kit) -> None:
    s = SessionContext("sess-a")
    step = kit.identity.start(s, mrn=PatientText("syn-000101"), dob=PatientText("14/03/1985"))
    assert step.status == "challenge_issued"
    ok = kit.identity.confirm(s, PatientText(_code(kit)))
    assert ok.status == "verified" and ok.verified_patient_id == PATIENT.patient_id
    assert kit.identity.session_context("sess-a").verified_patient_id == PATIENT.patient_id


def test_otp_is_sent_in_the_patients_language_through_the_gate(kit) -> None:
    kit.identity.start(SessionContext("s"), mrn="SYN-000101", dob="1985-03-14")
    assert "کوڈ" in kit.sent("sms")[0]  # PATIENT prefers Urdu
    assert kit.audit.entries[0].action == "patient_message.gate"


def test_phone_plus_dob_works_and_an_ambiguous_phone_does_not(kit) -> None:
    assert (
        kit.identity.start(SessionContext("s1"), phone="+92 000 000 0101", dob="14-03-1985").status
        == "challenge_issued"
    )
    assert len(kit.sent("sms")) == 1
    twin = PATIENT.__class__(OTHER.patient_id, "SYN-000199", PATIENT.date_of_birth, PATIENT.phone)
    kit.directory.patients.append(twin)
    kit.identity.start(SessionContext("s2"), phone=PATIENT.phone, dob="1985-03-14")
    assert len(kit.sent("sms")) == 1  # no code for an ambiguous match (human path)


def test_wrong_details_get_the_same_answer_and_no_code(kit) -> None:
    step = kit.identity.start(SessionContext("s"), mrn="SYN-000101", dob="1999-01-01")
    assert step.status == "challenge_issued"  # no enumeration
    assert kit.sent("sms") == []
    assert kit.identity.start(SessionContext("s3"), mrn="SYN-999999", dob="1985-03-14").status == (
        "challenge_issued"
    )


def test_three_failures_lock_session_and_identifier_for_15_minutes(kit) -> None:
    s = SessionContext("sess-lock")
    for _ in range(2):
        assert (
            kit.identity.start(s, mrn="SYN-000101", dob="2000-01-01").status == "challenge_issued"
        )
    assert kit.identity.start(s, mrn="SYN-000101", dob="2000-01-01").status == "locked"
    assert kit.alerts.alerts[-1].kind == "identity_locked"
    assert "could not verify your identity" in kit.sent("chat")[-1]
    # Correct details now are still refused, in this session and in a new one (same identifier).
    assert kit.identity.start(s, mrn="SYN-000101", dob="1985-03-14").status == "locked"
    assert (
        kit.identity.start(SessionContext("other"), mrn="SYN-000101", dob="1985-03-14").status
        == "locked"
    )
    assert kit.sent("sms") == []
    kit.clock.advance(minutes=15, seconds=1)
    assert kit.identity.start(s, mrn="SYN-000101", dob="1985-03-14").status == "challenge_issued"


def test_wrong_and_expired_codes_count_as_failures(kit) -> None:
    s = SessionContext("sess-otp")

    def wrong(code: str) -> str:
        return "000000" if code != "000000" else "111111"

    kit.identity.start(s, mrn="SYN-000101", dob="1985-03-14")
    assert kit.identity.confirm(s, wrong(_code(kit))).status == "failed"  # failure 1
    kit.identity.start(s, mrn="SYN-000101", dob="1985-03-14")
    kit.clock.advance(minutes=6)
    assert kit.identity.confirm(s, _code(kit)).status == "failed"  # failure 2: expired
    kit.identity.start(s, mrn="SYN-000101", dob="1985-03-14")
    assert kit.identity.confirm(s, wrong(_code(kit))).status == "locked"  # failure 3


def test_confirm_without_a_challenge_fails(kit) -> None:
    assert kit.identity.confirm(SessionContext("nothing"), "123456").status == "failed"


def test_every_attempt_is_audited_without_identifiers(kit) -> None:
    s = SessionContext("sess-audit")
    kit.identity.start(s, mrn="SYN-000101", dob="1985-03-14")
    code = _code(kit)
    kit.identity.confirm(s, code)
    attempts = [e for e in kit.audit.entries if e.action == "identity.attempt"]
    assert [e.details["outcome"] for e in attempts] == ["otp_sent", "verified"]
    blob = repr([e.details for e in attempts]) + repr([e.entity_id for e in attempts])
    for secret in ("SYN-000101", "1985", code, PATIENT.phone, "sess-audit"):
        assert secret not in blob


def test_an_unaudited_attempt_does_not_proceed(kit) -> None:
    kit.audit.fail = True
    with pytest.raises(RuntimeError):
        kit.identity.start(SessionContext("s"), mrn="SYN-000101", dob="1985-03-14")


def test_missing_identifier_is_bad_input(kit) -> None:
    assert kit.identity.start(SessionContext("s"), dob="1985-03-14").status == "bad_input"


@pytest.mark.parametrize(
    "raw", ["1985-03-14", "14/03/1985", "14-03-1985", "۱۴/۰۳/۱۹۸۵", PatientText("14.03.1985")]
)
def test_dob_parser(raw) -> None:
    assert str(parse_dob(raw)) == "1985-03-14"


@pytest.mark.parametrize("raw", ["31/02/1985", "yesterday", "", None, 19850314])
def test_dob_parser_rejects(raw) -> None:
    assert parse_dob(raw) is None
