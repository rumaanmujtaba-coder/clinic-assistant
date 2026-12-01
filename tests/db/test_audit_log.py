"""Audit log: append-only, hash-chained, AI traceability (CLAUDE.md rule 4)."""

from __future__ import annotations

import json

import psycopg
import pytest

from scripts.audit.verify_chain import verify


def _append(conn: psycopg.Connection, **extra: object) -> None:
    values = {
        "actor_type": "service",
        "actor_id": "test",
        "action": "test.event",
        "entity_type": "test",
        "details": json.dumps({"n": 1}),
        **extra,
    }
    cols = ", ".join(values)
    conn.execute(
        f"INSERT INTO audit_log ({cols}) VALUES ({', '.join(['%s'] * len(values))})",  # noqa: S608
        tuple(values.values()),
    )


def test_app_and_worker_can_append(app_conn, worker_conn, su) -> None:
    before = su.execute("SELECT count(*) FROM audit_log").fetchone()[0]
    _append(app_conn)
    _append(worker_conn)
    assert su.execute("SELECT count(*) FROM audit_log").fetchone()[0] == before + 2
    count, breaks = verify(su)
    assert breaks == [] and count == before + 2


def test_client_cannot_choose_seq_hash_or_time(app_conn, su) -> None:
    _append(
        app_conn, seq=999999, prev_hash="f" * 64, hash="e" * 64, occurred_at="2000-01-01T00:00:00Z"
    )
    row = su.execute(
        "SELECT seq, prev_hash, hash, occurred_at > now() - interval '1 minute' "
        "FROM audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    assert row[0] != 999999 and row[1] != "f" * 64 and row[2] != "e" * 64 and row[3]
    assert verify(su)[1] == []


def test_ai_entry_requires_model_prompt_and_sources(app_conn) -> None:
    with pytest.raises(psycopg.errors.CheckViolation, match="audit_log_ai_traceable"):
        _append(app_conn, actor_type="ai", actor_id="llm")
    with pytest.raises(psycopg.errors.CheckViolation):
        _append(
            app_conn,
            actor_type="ai",
            actor_id="llm",
            model_id="m",
            prompt_version="p",
            source_links=json.dumps([]),
        )
    _append(
        app_conn,
        actor_type="ai",
        actor_id="llm",
        model_id="Qwen3-4B-Instruct-2507-FP8",
        prompt_version="triage-v1",
        source_links=json.dumps([{"kind": "transcript_span", "ref": "synthetic:1-5"}]),
    )


def test_app_cannot_read_audit_log(app_conn) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute("SELECT count(*) FROM audit_log")


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE audit_log SET details = '{\"n\": 2}' "
        "WHERE seq = (SELECT min(seq) + 1 FROM audit_log)",
        "UPDATE audit_log SET actor_id = 'someone_else' "
        "WHERE seq = (SELECT max(seq) FROM audit_log)",
        "DELETE FROM audit_log WHERE seq = (SELECT min(seq) + 1 FROM audit_log)",
        "UPDATE audit_log SET occurred_at = occurred_at - interval '1 day' "
        "WHERE seq = (SELECT min(seq) FROM audit_log)",
    ],
    ids=["edit-details", "edit-actor-last-row", "delete-middle", "backdate"],
)
def test_verifier_detects_superuser_tampering(app_conn, tx_su, tamper: str) -> None:
    for _ in range(3):
        _append(app_conn)
    assert verify(tx_su)[1] == []
    tx_su.execute("SET LOCAL session_replication_role = replica")  # disables triggers
    assert tx_su.execute(tamper).rowcount == 1
    _, breaks = verify(tx_su)
    assert breaks, "tampering was not detected"


def test_verifier_detects_recomputed_row_hash(app_conn, tx_su) -> None:
    """Re-hashing an edited row correctly still breaks the link to the next row."""
    for _ in range(2):
        _append(app_conn)
    tx_su.execute("SET LOCAL session_replication_role = replica")
    target = tx_su.execute("SELECT max(seq) - 1 FROM audit_log").fetchone()[0]
    tx_su.execute("UPDATE audit_log SET details = '{\"forged\": true}' WHERE seq = %s", (target,))
    tx_su.execute(
        "UPDATE audit_log a SET hash = encode(sha256(convert_to(a.prev_hash || "
        "audit_canonical(a), 'UTF8')), 'hex') WHERE seq = %s",
        (target,),
    )
    breaks = verify(tx_su)[1]
    assert [(b.seq, b.kind) for b in breaks] == [(target + 1, "prev_hash")]


def test_verify_chain_cli_reports(test_db, capsys) -> None:
    from scripts.audit.verify_chain import main

    assert main(["--db", test_db]) == 0
    assert "intact" in capsys.readouterr().out
