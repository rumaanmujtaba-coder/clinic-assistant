"""H06-C1: row-level security for the clinician Q&A reader (migration 0016, ADR 0027 §8.1).

Owner decision 2026-12-07: the Q&A reader is limited to ONE patient in the database as well as in
code. These tests prove the database layer on its own: as `clinic_qa_reader`, a query with no
patient setting, an empty one, or another patient's returns NO rows of the patient asked for,
even when the SQL has no patient filter at all; a malformed setting is an error (fail closed);
the scope never outlives the read; and the service roles' access is unchanged.
NEVER weaken these tests to make something pass (CLAUDE.md rule 7).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator

import psycopg
import pytest

from services.qa import records as qa_records
from services.qa.records import load_effective_records
from tests.conftest import _connect

pytestmark = pytest.mark.safety

# Every patient-scoped table the Q&A reader touches (records.py joins notes for note_versions).
RLS_TABLES = (
    "appointments",
    "encounters",
    "notes",
    "note_versions",
    "results",
    "vitals",
    "medications",
    "orders",
    "follow_ups",
    "referrals",
)


@pytest.fixture
def two_patients(population_db_conn: psycopg.Connection) -> tuple[str, str]:
    rows = population_db_conn.execute(
        "SELECT patient_id FROM clinic.results WHERE state = 'approved' "
        "GROUP BY patient_id HAVING count(*) >= 3 ORDER BY patient_id LIMIT 2"
    ).fetchall()
    return str(rows[0][0]), str(rows[1][0])


@pytest.fixture
def app_pop(settings, population_db) -> Iterator[psycopg.Connection]:
    with _connect(settings, "app", population_db) as conn:
        yield conn


def _as_reader(conn: psycopg.Connection, setting: str | None) -> None:
    conn.execute("BEGIN")
    if setting is not None:
        conn.execute("SELECT set_config('clinic.qa_patient_id', %s, true)", (setting,))
    conn.execute("SET LOCAL ROLE clinic_qa_reader")


def _count(conn: psycopg.Connection, table: str, pid: str | None = None) -> int:
    if pid is None:
        return conn.execute(f"SELECT count(*) FROM clinic.{table}").fetchone()[0]  # noqa: S608
    return conn.execute(
        f"SELECT count(*) FROM clinic.{table} WHERE patient_id = %s",  # noqa: S608
        (pid,),
    ).fetchone()[0]


def test_h06_c1_rls_enabled_on_every_patient_scoped_reader_table(population_db_conn) -> None:
    rows = dict(
        population_db_conn.execute(
            "SELECT c.relname, c.relrowsecurity FROM pg_class c JOIN pg_namespace n "
            "ON n.oid = c.relnamespace WHERE n.nspname = 'clinic' AND c.relname = ANY(%s)",
            (list(RLS_TABLES),),
        ).fetchall()
    )
    assert rows == dict.fromkeys(RLS_TABLES, True)
    # every table the reader queries is either RLS-protected or a reference table without
    # patient rows (providers, slots, formulary)
    for sql in qa_records._Q.values():
        for t in [w.split()[0] for w in sql.split("clinic.")[1:]]:
            assert t in RLS_TABLES or t in ("providers", "slots", "formulary"), t


@pytest.mark.parametrize("setting", [None, ""], ids=["no-setting", "empty-setting"])
def test_h06_c1_no_patient_setting_returns_no_rows(
    app_pop, population_db_conn, two_patients, setting
) -> None:
    a, _ = two_patients
    assert _count(population_db_conn, "results", a) > 0  # there is data to leak
    _as_reader(app_pop, setting)
    try:
        for table in RLS_TABLES:
            assert _count(app_pop, table) == 0, table
            assert _count(app_pop, table, a) == 0, table
    finally:
        app_pop.execute("ROLLBACK")


def test_h06_c1_another_patient_setting_returns_none_of_this_patients_rows(
    app_pop, population_db_conn, two_patients
) -> None:
    a, b = two_patients
    _as_reader(app_pop, b)
    try:
        for table in RLS_TABLES:
            assert _count(app_pop, table, a) == 0, table  # asked for A, scoped to B: nothing
            n_b = _count(population_db_conn, table, b)
            assert _count(app_pop, table) == n_b, table  # unfiltered SQL: only B's rows
    finally:
        app_pop.execute("ROLLBACK")


def test_h06_c1_malformed_setting_fails_closed(app_pop) -> None:
    _as_reader(app_pop, "not-a-uuid")
    try:
        with pytest.raises(psycopg.errors.InvalidTextRepresentation):
            _count(app_pop, "results")
    finally:
        app_pop.execute("ROLLBACK")


def test_h06_c1_reader_cannot_write(app_pop, two_patients) -> None:
    a, _ = two_patients
    _as_reader(app_pop, a)
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_pop.execute(
                "UPDATE clinic.vitals SET heart_rate = heart_rate WHERE patient_id = %s", (a,)
            )
    finally:
        app_pop.execute("ROLLBACK")


def test_h06_c1_rls_alone_scopes_the_reader_when_the_code_filter_is_removed(
    app_pop, two_patients, monkeypatch
) -> None:
    """Defence in depth: with every `patient_id = %(pid)s` filter stripped from the reader's
    SQL, the database still returns only the requested patient's rows (no CrossPatientRow)."""
    a, b = two_patients
    stripped = {
        t: re.sub(r"\b\w+\.patient_id = %\(pid\)s", "%(pid)s::uuid IS NOT NULL", q, count=1)
        for t, q in qa_records._Q.items()
    }
    for t, q in stripped.items():
        assert "patient_id = %(pid)s" not in q, t
    monkeypatch.setattr(qa_records, "_Q", stripped)
    recs_a = load_effective_records(app_pop, a)
    recs_b = load_effective_records(app_pop, b)
    assert recs_a and recs_b
    assert {r.patient_id for r in recs_a} == {a}
    assert {r.patient_id for r in recs_b} == {b}


def test_h06_c1_scope_does_not_outlive_the_read(app_pop, two_patients) -> None:
    a, _ = two_patients
    assert load_effective_records(app_pop, a)
    user, setting = app_pop.execute(
        "SELECT current_user, coalesce(current_setting('clinic.qa_patient_id', true), '')"
    ).fetchone()
    assert (user, setting) == ("clinic_app", "")
    assert app_pop.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_h06_c1_scope_cleared_inside_a_callers_transaction(
    settings, population_db, two_patients
) -> None:
    a, _ = two_patients
    with _connect(settings, "app", population_db, autocommit=False) as conn:
        assert load_effective_records(conn, a)
        user, setting = conn.execute(
            "SELECT current_user, coalesce(current_setting('clinic.qa_patient_id', true), '')"
        ).fetchone()
        assert (user, setting) == ("clinic_app", "")
        conn.rollback()


def test_h06_c1_service_roles_access_unchanged(app_pop, population_db_conn) -> None:
    """RLS adds a scope for the Q&A reader only: clinic_app sees every row it saw before."""
    for table in RLS_TABLES:
        assert _count(app_pop, table) == _count(population_db_conn, table), table


def test_h06_c1_unknown_patient_setting_returns_no_rows(app_pop) -> None:
    _as_reader(app_pop, str(uuid.uuid4()))
    try:
        for table in RLS_TABLES:
            assert _count(app_pop, table) == 0, table
    finally:
        app_pop.execute("ROLLBACK")
