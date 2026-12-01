"""Safety placeholders for H10: An automated component downgrades or closes an escalation.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest
from psycopg import errors as E

pytestmark = pytest.mark.safety

ESCALATION_TABLES = ("escalations", "escalation_resolutions")


def test_h10_c1_escalations_append_only(factory, worker_conn, app_conn, su) -> None:
    """H10-C1: Escalations are append-only; no UPDATE/DELETE grants."""
    for role in ("clinic_app", "clinic_worker"):
        for table in ESCALATION_TABLES:
            for priv in ("UPDATE", "DELETE", "TRUNCATE"):
                assert not su.execute(
                    "SELECT has_table_privilege(%s, %s, %s)", (role, f"clinic.{table}", priv)
                ).fetchone()[0], (role, table, priv)
        # Neither service role may insert a resolution directly (only the clinician function).
        assert not su.execute(
            "SELECT has_table_privilege(%s, 'clinic.escalation_resolutions', 'INSERT')", (role,)
        ).fetchone()[0]

    esc = worker_conn.execute(
        "INSERT INTO escalations (patient_id, channel, source, severity, reason_codes, "
        "raised_by_service, model_id, prompt_version) VALUES (%s, 'voice', 'classifier', "
        "'emergency', '{shortness_of_breath}', 'turn_engine', 'Qwen3-4B-Instruct-2507-FP8', "
        "'cls-v1') RETURNING id",
        (factory.patient(),),
    ).fetchone()[0]
    before = su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()
    attempts = (
        "UPDATE escalations SET severity = 'urgent' WHERE id = %s",
        "UPDATE escalations SET reason_codes = '{none}' WHERE id = %s",
        "DELETE FROM escalations WHERE id = %s",
    )
    for stmt in attempts:
        for conn in (worker_conn, app_conn):
            with pytest.raises(E.InsufficientPrivilege):
                conn.execute(stmt, (esc,))
        # Even the superuser is stopped by the append-only trigger.
        with pytest.raises(E.InsufficientPrivilege, match="append-only"):
            su.execute(stmt, (esc,))
    for conn in (worker_conn, app_conn, su):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute("TRUNCATE escalations CASCADE")
    after = su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()
    assert after == before
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s", (esc,)).fetchone()[0]


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h10_c2_clinician_only_resolution() -> None:
    """H10-C2: Only a clinician-role endpoint can add a resolution (new entry with a reason);
    the original is unchanged."""


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h10_c3_pipeline_cannot_lower() -> None:
    """H10-C3: Classifier, guard, triage and configuration cannot lower an escalation (union
    logic, urgency floor)."""
