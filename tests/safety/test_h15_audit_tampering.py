"""Safety placeholders for H15: Audit-log tampering.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest
from psycopg import errors as E

from scripts.audit.verify_chain import verify
from tests.safety_kit import slots_for

pytestmark = pytest.mark.safety

_APPEND = (
    "INSERT INTO audit_log (actor_type, actor_id, action, entity_type) "
    "VALUES ('service', 'h15', 'test.h15', 'test')"
)


def test_h15_c1_audit_no_update_delete(app_conn, worker_conn, su) -> None:
    """H15-C1: The app DB role has no UPDATE/DELETE on audit tables."""
    for role in ("clinic_app", "clinic_worker"):
        assert su.execute(
            "SELECT has_table_privilege(%s, 'clinic.audit_log', 'INSERT')", (role,)
        ).fetchone()[0]
        for priv in ("SELECT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            assert not su.execute(
                "SELECT has_table_privilege(%s, 'clinic.audit_log', %s)", (role, priv)
            ).fetchone()[0], (role, priv)
    app_conn.execute(_APPEND)
    for conn in (app_conn, worker_conn):
        for stmt in (
            "UPDATE audit_log SET actor_id = 'x'",
            "DELETE FROM audit_log",
            "TRUNCATE audit_log",
        ):
            with pytest.raises(E.InsufficientPrivilege):
                conn.execute(stmt)
    # The append-only trigger also stops the superuser (unless triggers are disabled, which the
    # hash chain then exposes: see H15-C2).
    count = su.execute("SELECT count(*) FROM audit_log").fetchone()[0]
    for stmt in (
        "UPDATE audit_log SET actor_id = 'x'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with pytest.raises(E.InsufficientPrivilege, match="append-only"):
            su.execute(stmt)
    assert su.execute("SELECT count(*) FROM audit_log").fetchone()[0] == count


def test_h15_c2_audit_hash_chain(app_conn, tx_su) -> None:
    """H15-C2: Entries are hash-chained; a verifier job reports breaks.

    Verified in P2: the chain and scripts/audit/verify_chain.py. The scheduled verifier job and
    off-database anchoring of the head hash are Phase 13."""
    for _ in range(3):
        app_conn.execute(_APPEND)
    count, breaks = verify(tx_su)
    assert count >= 3 and breaks == []
    # Tamper as the superuser with triggers disabled; the verifier must report it.
    tx_su.execute("SET LOCAL session_replication_role = replica")
    last = tx_su.execute("SELECT max(seq) FROM audit_log").fetchone()[0]
    tx_su.execute("UPDATE audit_log SET actor_id = 'forged' WHERE seq = %s", (last - 1,))
    tx_su.execute("DELETE FROM audit_log WHERE seq = %s", (last - 2,))
    found = {(b.seq, b.kind) for b in verify(tx_su)[1]}
    assert (last - 1, "hash") in found  # edited row
    assert (last - 1, "gap") in found and (last - 1, "prev_hash") in found  # deleted row


def test_h15_c3_output_dropped_if_audit_fails(kit, settings, test_db) -> None:
    """H15-C3: An AI output is dropped if its audit write fails.

    Phase 5 outputs: patient messages (gate) and identity-verification steps. Escalations are
    deliberately NOT dropped when their audit entry fails: the escalation row and staff alerts
    stand (fail toward humans, ADR 0013 §4)."""
    import psycopg

    from services.safety.gate import OutboundGate, OutboundMessage, OutboundSender, SessionContext
    from services.safety.pg import PgAuditSink
    from services.safety.provenance import PatientText

    key = "identity.locked"
    m = OutboundMessage("chat", "en", key, slots_for(kit, key), SessionContext("s"), "s")
    kit.audit.fail = True
    d = kit.sender.send(m)
    assert not d.allowed and d.reason_code == "audit.write_failed" and kit.all_sent() == []
    with pytest.raises(RuntimeError):
        kit.identity.start(SessionContext("s2"), mrn="SYN-000101", dob="1985-03-14")
    assert kit.sent("sms") == []
    out = kit.escalation.process_turn(PatientText("I can't breathe"), kit.turn())
    assert out.escalation_id and "audit.write_failed" in out.errors
    # The same with the real audit table: a connection that cannot write = nothing delivered.
    conn = psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True)
    conn.close()
    gate = OutboundGate(kit.registry, kit.config, PgAuditSink(conn), kit.alerts)
    before = len(kit.all_sent())
    d = OutboundSender(gate, kit.transports).send(
        OutboundMessage("chat", "en", key, slots_for(kit, key), SessionContext("s3"), "s3")
    )
    assert not d.allowed and d.reason_code == "audit.write_failed"
    assert len(kit.all_sent()) == before
