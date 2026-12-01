"""Referential and logical integrity after loading the small synthetic population."""

from __future__ import annotations

import pytest

from scripts.audit.verify_chain import verify

ZERO_QUERIES = {
    "non_synthetic_patients": "SELECT count(*) FROM patients WHERE NOT synthetic",
    "bad_mrn": "SELECT count(*) FROM patients WHERE mrn !~ '^SYN-'",
    "encounter_without_note": """
        SELECT count(*) FROM encounters e
         WHERE NOT EXISTS (SELECT 1 FROM notes n WHERE n.encounter_id = e.id)""",
    "note_patient_mismatch": """
        SELECT count(*) FROM notes n JOIN encounters e ON e.id = n.encounter_id
         WHERE n.patient_id <> e.patient_id""",
    "approved_note_not_by_treating_clinician": """
        SELECT count(*) FROM note_versions nv
          JOIN notes n ON n.id = nv.note_id
          JOIN encounters e ON e.id = n.encounter_id
          JOIN providers p ON p.id = e.provider_id
         WHERE nv.state = 'approved' AND nv.approved_by IS DISTINCT FROM p.user_id""",
    "approval_before_encounter_end": """
        SELECT count(*) FROM note_versions nv JOIN notes n ON n.id = nv.note_id
          JOIN encounters e ON e.id = n.encounter_id
         WHERE nv.state = 'approved' AND nv.approved_at < e.ended_at""",
    "approved_without_audit": """
        SELECT count(*) FROM note_versions nv
         WHERE nv.state = 'approved' AND NOT EXISTS (
           SELECT 1 FROM audit_log a WHERE a.entity_type = 'note_version'
              AND a.entity_id = nv.id::text AND a.action = 'artifact.approved')""",
    "completed_appointment_without_encounter": """
        SELECT count(*) FROM appointments a WHERE a.status = 'completed'
           AND NOT EXISTS (SELECT 1 FROM encounters e WHERE e.appointment_id = a.id)""",
    "encounter_appointment_patient_mismatch": """
        SELECT count(*) FROM encounters e JOIN appointments a ON a.id = e.appointment_id
         WHERE a.patient_id <> e.patient_id OR a.provider_id <> e.provider_id""",
    "booked_slot_without_live_appointment": """
        SELECT count(*) FROM slots s WHERE s.status = 'booked' AND NOT EXISTS (
          SELECT 1 FROM appointments a WHERE a.slot_id = s.id AND a.status <> 'cancelled')""",
    "result_patient_mismatch": """
        SELECT count(*) FROM results r JOIN orders o ON o.id = r.order_id
         WHERE r.patient_id <> o.patient_id""",
    "resulted_order_without_results": """
        SELECT count(*) FROM orders o WHERE o.status = 'resulted'
           AND NOT EXISTS (SELECT 1 FROM results r WHERE r.order_id = o.id)""",
    "pending_order_with_results": """
        SELECT count(*) FROM orders o WHERE o.status = 'ordered'
           AND EXISTS (SELECT 1 FROM results r WHERE r.order_id = o.id)""",
    "follow_up_note_mismatch": """
        SELECT count(*) FROM follow_ups f JOIN note_versions nv ON nv.id = f.note_version_id
         WHERE nv.patient_id <> f.patient_id""",
    "prescriber_not_clinician": """
        SELECT count(*) FROM medications m JOIN users u ON u.id = m.prescribed_by
         WHERE u.role <> 'clinician'""",
    "synthetic_staff_can_log_in_format": """
        SELECT count(*) FROM users
         WHERE username LIKE 'syn.%' AND password_hash NOT LIKE '%AAAA'""",
}


@pytest.mark.parametrize("check", sorted(ZERO_QUERIES))
def test_integrity_zero(population_db_conn, check: str) -> None:
    assert population_db_conn.execute(ZERO_QUERIES[check]).fetchone()[0] == 0, check


def test_population_has_the_requested_shapes(population_db_conn) -> None:
    one = lambda q: population_db_conn.execute(q).fetchone()[0]  # noqa: E731
    assert one("SELECT count(*) FROM patients WHERE mrn LIKE 'SYN-_______'") == 1_000
    assert one("SELECT count(*) FROM encounters") == 10_000
    for status in ("completed", "no_show", "cancelled", "booked"):
        assert one(f"SELECT count(*) FROM appointments WHERE status = '{status}'") > 0  # noqa: S608
    assert one("SELECT count(*) FROM waitlist") > 0
    assert one("SELECT count(*) FROM referrals WHERE state = 'issued'") > 0
    assert (
        one(
            "SELECT count(*) FROM follow_ups WHERE state = 'scheduled' "
            "AND due_date < DATE '2026-12-01'"
        )
        > 0
    )  # overdue
    assert one("SELECT count(*) FROM orders WHERE status = 'ordered'") > 0  # pending results
    assert one("SELECT count(*) FROM results WHERE state = 'draft'") > 0  # awaiting review
    assert one("SELECT count(*) FROM note_versions WHERE state = 'approved'") > 9_000
    assert one("SELECT min(starts_at)::date FROM slots") == __import__("datetime").date(2026, 11, 3)
    assert one("SELECT count(DISTINCT starts_at::date) FROM slots") >= 40  # 8-week window


def test_audit_chain_intact_after_load(population_db_conn) -> None:
    count, breaks = verify(population_db_conn)
    assert breaks == [] and count > 20_000
