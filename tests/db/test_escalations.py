"""Escalations (CLAUDE.md rule 2): append-only; closed only by a clinician, as a new row."""

from __future__ import annotations

import psycopg
import pytest
from psycopg import errors as E

RESOLVE = "SELECT resolve_escalation(%s, %s, %s)"


def raise_escalation(conn: psycopg.Connection, patient_id) -> object:
    return conn.execute(
        "INSERT INTO escalations (patient_id, channel, source, severity, reason_codes, "
        "raised_by_service) VALUES (%s, 'chat', 'rules', 'emergency', '{chest_pain}', "
        "'turn_engine') RETURNING id",
        (patient_id,),
    ).fetchone()[0]


def snapshot(su: psycopg.Connection, esc) -> tuple:
    return su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (esc,)).fetchone()


def test_worker_and_app_can_raise(factory, worker_conn, app_conn, su) -> None:
    p = factory.patient()
    for conn in (worker_conn, app_conn):
        esc = raise_escalation(conn, p)
        assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s", (esc,)).fetchone()[
            0
        ]


@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE escalations SET severity = 'urgent' WHERE id = %s",
        "DELETE FROM escalations WHERE id = %s",
    ],
)
def test_no_downgrade_or_delete_by_any_role(stmt, factory, worker_conn, app_conn, su) -> None:
    esc = raise_escalation(worker_conn, factory.patient())
    before = snapshot(su, esc)
    for conn in (worker_conn, app_conn):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(stmt, (esc,))
    with pytest.raises(E.InsufficientPrivilege, match="append-only"):
        su.execute(stmt, (esc,))
    assert snapshot(su, esc) == before


def test_automated_roles_cannot_resolve(factory, worker_conn, app_conn, su) -> None:
    esc = raise_escalation(worker_conn, factory.patient())
    clinician = factory.user("clinician")
    with pytest.raises(E.InsufficientPrivilege):  # worker has no EXECUTE at all
        worker_conn.execute(RESOLVE, (esc, clinician.token, "closing it"))
    for conn in (worker_conn, app_conn):  # nobody may insert a resolution directly
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO escalation_resolutions (escalation_id, resolved_by, reason) "
                "VALUES (%s, %s, 'auto')",
                (esc, clinician.id),
            )
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s", (esc,)).fetchone()[0]


@pytest.mark.parametrize("role", ["front_desk", "nurse", "admin", "patient"])
def test_only_clinician_resolves(role, factory, worker_conn, app_conn, su) -> None:
    esc = raise_escalation(worker_conn, factory.patient())
    actor = factory.user(role)
    with pytest.raises(E.InsufficientPrivilege, match="only a clinician"):
        app_conn.execute(RESOLVE, (esc, actor.token, "Reviewed and safe."))
    # Even a superuser inserting directly must name an active clinician.
    with pytest.raises(E.InsufficientPrivilege, match="only an active clinician"):
        su.execute(
            "INSERT INTO escalation_resolutions (escalation_id, resolved_by, reason) "
            "VALUES (%s, %s, 'Reviewed.')",
            (esc, actor.id),
        )
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s", (esc,)).fetchone()[0]


def test_clinician_resolution_is_a_new_row_with_reason(factory, worker_conn, app_conn, su) -> None:
    esc = raise_escalation(worker_conn, factory.patient())
    before = snapshot(su, esc)
    clinician = factory.user("clinician")
    for bad in ("", "  ", None):
        with pytest.raises((E.CheckViolation, E.NotNullViolation)):
            app_conn.execute(RESOLVE, (esc, clinician.token, bad))
    res_id = app_conn.execute(
        RESOLVE, (esc, clinician.token, "Called patient; ED attended.")
    ).fetchone()[0]
    assert snapshot(su, esc) == before  # the escalation itself is unchanged
    row = su.execute(
        "SELECT escalation_id, resolved_by, reason FROM escalation_resolutions WHERE id = %s",
        (res_id,),
    ).fetchone()
    assert row == (esc, clinician.id, "Called patient; ED attended.")
    assert not su.execute("SELECT is_open FROM escalation_status WHERE id = %s", (esc,)).fetchone()[
        0
    ]
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log "
            "WHERE action = 'escalation.resolved' AND entity_id = %s",
            (str(esc),),
        ).fetchone()[0]
        == 1
    )
    # A resolution can't be edited, deleted, or replaced.
    with pytest.raises(E.UniqueViolation):
        app_conn.execute(RESOLVE, (esc, clinician.token, "Second resolution."))
    with pytest.raises(E.InsufficientPrivilege, match="append-only"):
        su.execute("DELETE FROM escalation_resolutions WHERE id = %s", (res_id,))


def test_deactivated_clinician_cannot_resolve(factory, worker_conn, app_conn, su) -> None:
    esc = raise_escalation(worker_conn, factory.patient())
    clinician = factory.user("clinician")
    su.execute("UPDATE users SET is_active = false WHERE id = %s", (clinician.id,))
    with pytest.raises(E.InvalidAuthorizationSpecification):
        app_conn.execute(RESOLVE, (esc, clinician.token, "Reviewed."))
