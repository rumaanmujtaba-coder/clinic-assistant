"""The seed-only transition path (ADR 0011) cannot be used by services or to bypass roles."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from psycopg import errors as E

from tests.artifacts import SPECS, state_of

SEED = "SELECT seed_transition(%s, %s, %s::uuid[], %s::uuid[], %s::timestamptz[])"


def test_services_cannot_execute_seed_transition(factory, worker_conn, app_conn, su) -> None:
    for role in ("clinic_app", "clinic_worker"):
        assert not su.execute(
            "SELECT has_function_privilege(%s, "
            "'clinic.seed_transition(text, text, uuid[], uuid[], timestamptz[])', 'EXECUTE')",
            (role,),
        ).fetchone()[0]
    spec = SPECS[0]
    draft = spec.make(factory, worker_conn)
    clinician = factory.user("clinician")
    now = datetime.now(UTC)
    for conn in (app_conn, worker_conn):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(SEED, ("note_version", "approved", [draft], [clinician.id], [now]))
    assert state_of(su, spec, draft) == "draft"


def test_seed_path_still_checks_roles_and_constraints(factory, worker_conn, su) -> None:
    spec = SPECS[0]
    draft = spec.make(factory, worker_conn)
    nurse = factory.user("nurse")
    now = datetime.now(UTC)
    with pytest.raises(E.InsufficientPrivilege, match="role in"):
        su.execute(SEED, ("note_version", "approved", [draft], [nurse.id], [now]))
    with pytest.raises(E.RaiseException, match="does not support"):
        su.execute(SEED, ("template_version", "approved", [draft], [nurse.id], [now]))
    clinician = factory.user("clinician")
    # A draft cannot jump straight to an effect state through the seed path either.
    fu = next(s for s in SPECS if s.artifact == "follow_up")
    fu_draft = fu.make(factory, worker_conn)
    with pytest.raises(E.CheckViolation):
        su.execute(SEED, ("follow_up", "scheduled", [fu_draft], [clinician.id], [now]))
    su.execute(SEED, ("note_version", "approved", [draft], [clinician.id], [now]))
    row = su.execute(
        "SELECT state, approved_by FROM note_versions WHERE id = %s", (draft,)
    ).fetchone()
    assert row == ("approved", clinician.id)
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log WHERE entity_id = %s AND action = 'artifact.approved' "
            "AND details->>'seed' = 'true'",
            (str(draft),),
        ).fetchone()[0]
        == 1
    )
