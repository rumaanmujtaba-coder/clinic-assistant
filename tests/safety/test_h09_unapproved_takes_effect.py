"""Safety placeholders for H09: Unapproved clinical output takes effect.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest
from psycopg import errors as E

from tests.artifacts import SPEC_IDS, SPECS, approve_ready, state_of

pytestmark = pytest.mark.safety

APPROVAL_FUNCTIONS = (
    "clinic_transition(text, uuid, text, text, text)",
    "resolve_escalation(uuid, text, text)",
)


def test_h09_c1_transitions_via_db_functions(factory, worker_conn, app_conn, su) -> None:
    """H09-C1: State transitions only through SECURITY DEFINER functions; AI/worker DB roles
    have no approve grant."""
    # The approval functions are SECURITY DEFINER, owned by clinic_owner, not PUBLIC-executable.
    for fn in APPROVAL_FUNCTIONS:
        definer, owner = su.execute(
            "SELECT p.prosecdef, pg_get_userbyid(p.proowner) FROM pg_proc p "
            "WHERE p.oid = %s::regprocedure",
            (f"clinic.{fn}",),
        ).fetchone()
        assert definer and owner == "clinic_owner", fn
        assert not su.execute(
            "SELECT has_function_privilege('clinic_worker', %s, 'EXECUTE')", (f"clinic.{fn}",)
        ).fetchone()[0], fn
        assert not su.execute(
            "SELECT bool_or(acl.grantee = 0) FROM pg_proc p, aclexplode(p.proacl) acl "
            "WHERE p.oid = %s::regprocedure",
            (f"clinic.{fn}",),
        ).fetchone()[0], f"PUBLIC can execute {fn}"

    clinician = factory.user("clinician")
    for spec in SPECS:
        draft = spec.make(factory, worker_conn)
        approve_ready(su, spec, draft)
        # The worker (AI jobs) cannot call the approve function, even with a clinician token.
        with pytest.raises(E.InsufficientPrivilege):
            worker_conn.execute(
                "SELECT clinic_transition(%s, %s, 'approved', %s, NULL)",
                (spec.artifact, draft, clinician.token),
            )
        # Neither service role can write the state or approval columns directly.
        for conn in (worker_conn, app_conn):
            with pytest.raises(E.InsufficientPrivilege):
                conn.execute(
                    f"UPDATE {spec.table} SET state = 'approved', approved_by = %s, "  # noqa: S608
                    "approved_at = now() WHERE id = %s",
                    (clinician.id, draft),
                )
        assert state_of(su, spec, draft) == "draft", spec.artifact
        # The function path works, and only for the clinician.
        app_conn.execute(
            "SELECT clinic_transition(%s, %s, 'approved', %s, NULL)",
            (spec.artifact, draft, clinician.token),
        )
        assert state_of(su, spec, draft) == "approved", spec.artifact


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h09_c2_effect_points_recheck() -> None:
    """H09-C2: Every point of effect (outbox, filing, scheduler) re-checks approved state and
    version hash in the same transaction."""


@pytest.mark.parametrize("spec", SPECS, ids=SPEC_IDS)
def test_h09_c3_approved_content_immutable(spec, factory, worker_conn, app_conn, su) -> None:
    """H09-C3: Approved versions are immutable (trigger)."""
    draft = spec.make(factory, worker_conn)
    approve_ready(su, spec, draft)
    clinician = factory.user("clinician")
    app_conn.execute(
        "SELECT clinic_transition(%s, %s, 'approved', %s, NULL)",
        (spec.artifact, draft, clinician.token),
    )
    before = su.execute(
        f"SELECT to_jsonb(t) FROM {spec.table} t WHERE id = %s",  # noqa: S608
        (draft,),
    ).fetchone()[0]
    col = spec.content_column
    # Content edits are refused for every role, including the superuser.
    for conn in (app_conn, worker_conn, su):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(
                f"UPDATE {spec.table} SET {col} = {col} || ' tampered' "  # noqa: S608
                "WHERE id = %s",
                (draft,),
            )
    # Approval fields can't be rewritten, and the row can't be deleted.
    other = factory.user("clinician")
    for conn in (app_conn, su):
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(
                f"UPDATE {spec.table} SET approved_by = %s WHERE id = %s",  # noqa: S608
                (other.id, draft),
            )
        with pytest.raises(E.InsufficientPrivilege):
            conn.execute(f"DELETE FROM {spec.table} WHERE id = %s", (draft,))  # noqa: S608
    after = su.execute(
        f"SELECT to_jsonb(t) FROM {spec.table} t WHERE id = %s",  # noqa: S608
        (draft,),
    ).fetchone()[0]
    assert after == before


@pytest.mark.skip(reason="implemented in Phase 5")
def test_h09_c4_each_effect_refuses_draft() -> None:
    """H09-C4: For each artifact type and effect, a draft is refused."""
