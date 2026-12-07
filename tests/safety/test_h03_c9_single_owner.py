"""H03-C9 after the owner correction of 2026-12-07 (ADR 0018 §8.6-§8.8; migration 0008).

- Single-owner TEMPLATE override: one eligible approver, written justification, guard B exactly
  `unsafe` (kept), deterministic checks `pass` on every form; every record states
  "single owner approval — no independent second check"; enforced in Postgres; templates only.
- Audited withdrawal of an approved template version: append-only, written reason, the original
  override rows stay and are marked superseded, a withdrawn version never takes effect.
- Account deactivation: audited, reason recorded, sessions revoked; a deactivated account cannot
  log in, act, approve or withdraw, and no longer counts as an override approver.

No model is called. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

from __future__ import annotations

import pytest
from psycopg import errors as E

from tests.safety.test_h03_dose_diagnosis_to_patient import (
    JUSTIFICATION,
    OVERRIDE_KEY,
    _draft,
    _override_db,
    _person,
    _seeing_scan,
    _session,
)

pytestmark = pytest.mark.safety

STATEMENT = "single owner approval — no independent second check"
REASON = "Second approval was not independent (same operator). Withdrawn; re-approved."


def _approve_single(conn, token: str) -> None:  # noqa: ANN001
    from services.approval_tool.owner_override import run_single_owner

    res = run_single_owner(conn, OVERRIDE_KEY, token, JUSTIFICATION, scan=_seeing_scan)
    assert res.status.startswith("approved"), res.status
    assert STATEMENT in res.status


def test_h03_c9_single_owner_override_approves_and_states_no_independent_check(
    settings, fresh_db
) -> None:
    from services.safety.pg import PgTemplateStore
    from services.safety.templates.registry import (
        INDEPENDENCE_STATEMENT,
        SINGLE_OWNER_BASIS,
        SINGLE_OWNER_LABEL,
    )

    assert INDEPENDENCE_STATEMENT == STATEMENT and STATEMENT in SINGLE_OWNER_LABEL
    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9so")
    with conn:
        tv = _draft(conn)[0]
        _u, tok = _person(conn, "clinician", "so-owner")
        _approve_single(conn, tok)
        assert _draft(conn)[1:] == ("approved", SINGLE_OWNER_BASIS, "unsafe", "pass")
        _t, appr = PgTemplateStore(conn, deploy_profile="production").current(OVERRIDE_KEY)
        assert appr.basis == SINGLE_OWNER_BASIS and appr.label == SINGLE_OWNER_LABEL
        assert appr.verdict is not None and appr.verdict.verdict == "unsafe"  # kept visible
        (independence,) = conn.execute(
            "SELECT independence FROM template_single_owner_overrides "
            "WHERE template_version_id = %s",
            (tv,),
        ).fetchone()
        assert independence == STATEMENT
        (details,) = conn.execute(
            "SELECT details FROM audit_log WHERE entity_id = %s "
            "AND action = 'template.approved_single_owner_override'",
            (str(tv),),
        ).fetchone()
        assert details["independence"] == STATEMENT and details["guard_verdict"] == "unsafe"
        for sql in (
            "UPDATE template_single_owner_overrides SET independence = independence",
            "DELETE FROM template_single_owner_overrides",
        ):
            with pytest.raises(E.InsufficientPrivilege, match="append-only"):
                conn.execute(sql)


def test_h03_c9_single_owner_refusals(settings, fresh_db) -> None:
    """Ineligible role, short justification, a statement other than the fixed one, a direct
    basis change without the record, and any service role are all refused by the database."""
    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9sr")
    with conn:
        tv = _draft(conn)[0]
        for role in ("nurse", "admin", "front_desk"):
            _u, tok = _person(conn, role, f"so-{role.replace('_', '')}")
            with pytest.raises(E.InsufficientPrivilege, match="may not override"):
                conn.execute(
                    "SELECT approve_template_single_owner(%s, %s, %s)", (tv, tok, JUSTIFICATION)
                )
        uid, tok = _person(conn, "clinician", "so-clin")
        with pytest.raises(E.CheckViolation, match="at least 20 characters"):
            conn.execute("SELECT approve_template_single_owner(%s, %s, %s)", (tv, tok, "short"))
        with pytest.raises(E.CheckViolation, match="deterministic checks"):  # not recorded yet
            conn.execute(
                "SELECT approve_template_single_owner(%s, %s, %s)", (tv, tok, JUSTIFICATION)
            )
        basis_sql = (
            "UPDATE template_versions SET approval_basis = 'guard_override_single_owner' "
            "WHERE id = %s"
        )
        with pytest.raises(E.InsufficientPrivilege):  # lifecycle column: functions only
            conn.execute(basis_sql, (tv,))
        conn.execute("SET ROLE clinic_owner")  # even the schema owner: no record, no basis
        try:
            with pytest.raises(E.CheckViolation, match="needs its override record"):
                conn.execute(basis_sql, (tv,))
        finally:
            conn.execute("RESET ROLE")
        with pytest.raises(E.CheckViolation):  # the statement is fixed by a CHECK
            conn.execute(
                "INSERT INTO template_single_owner_overrides (template_version_id, content_sha256,"
                " guard_model_id, guard_verdict, deterministic_checker, approver_id,"
                " approver_role, justification, independence) SELECT id, content_sha256,"
                " guard_model_id, 'unsafe', 'x-checker', %s, 'clinician', %s,"
                " 'independently reviewed' FROM template_versions WHERE id = %s",
                (uid, JUSTIFICATION, tv),
            )
        for role in ("clinic_app", "clinic_worker"):
            for fn in (
                "approve_template_single_owner(uuid, text, text)",
                "withdraw_template_approval(uuid, text, text)",
                "deactivate_user(text, text, text)",
            ):
                ok = conn.execute(
                    "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, f"clinic.{fn}")
                ).fetchone()[0]
                assert not ok, (role, fn)
        assert _draft(conn)[1] == "draft"


def test_h03_c9_single_owner_needs_unsafe_verdict_and_deterministic_pass(
    settings, fresh_db
) -> None:
    import dataclasses

    from services.approval_tool.owner_override import run_single_owner
    from services.safety.templates.registry import load_catalog

    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9sd")
    with conn:
        _u, tok = _person(conn, "clinician", "so-det")

        def finds_everything(text: str) -> list:
            return [*_seeing_scan(text), type("F", (), {"code": "dose.pattern"})()]

        res = run_single_owner(conn, OVERRIDE_KEY, tok, JUSTIFICATION, scan=finds_everything)
        assert res.status == "blocked: deterministic checks failed"
        assert _draft(conn)[1] == "draft"
        # A different draft content has no `unsafe` verdict on it: blocked before anything.
        cat = load_catalog()
        t = cat[OVERRIDE_KEY]
        en = t.forms["en"]
        changed = dataclasses.replace(
            t, forms={**t.forms, "en": dataclasses.replace(en, display=en.display + " ")}
        )
        with pytest.raises(SystemExit, match="no draft with the catalog content"):
            other = {**cat, OVERRIDE_KEY: changed}
            run_single_owner(conn, OVERRIDE_KEY, tok, JUSTIFICATION, templates=other,
                             scan=_seeing_scan)  # fmt: skip


def test_h03_c9_withdrawal_is_audited_append_only_and_supersedes_overrides(
    settings, fresh_db
) -> None:
    """Two-person override (as recorded on 2026-12-07) -> withdrawal: state withdrawn, never
    effective, override rows unchanged and marked superseded, reason recorded and audited;
    then a new version can be approved through the single-owner override."""
    from scripts.audit.list_template_overrides import list_overrides
    from services.approval_tool.override import run_override
    from services.approval_tool.withdraw import run_withdraw
    from services.safety.pg import PgTemplateStore
    from services.safety.templates.registry import TemplateError

    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9wd")
    with conn:
        tv = _draft(conn)[0]
        _u1, t1 = _person(conn, "clinician", "wd-1")
        _u2, t2 = _person(conn, "clinician", "wd-2")
        run_override(conn, OVERRIDE_KEY, t1, JUSTIFICATION, scan=_seeing_scan)
        assert run_override(conn, OVERRIDE_KEY, t2, JUSTIFICATION, scan=_seeing_scan).status == (
            "approved (two-person override)"
        )
        before = conn.execute(
            "SELECT id, justification, created_at FROM template_guard_overrides ORDER BY id"
        ).fetchall()
        version = conn.execute("SELECT version FROM template_versions WHERE id = %s", (tv,))
        version = version.fetchone()[0]
        _n, nurse = _person(conn, "nurse", "wd-nurse")
        with pytest.raises(E.InsufficientPrivilege, match="may not withdraw"):
            run_withdraw(conn, OVERRIDE_KEY, version, nurse, REASON)
        with pytest.raises(E.CheckViolation, match="at least 20 characters"):
            run_withdraw(conn, OVERRIDE_KEY, version, t1, "too short")
        with pytest.raises(E.CheckViolation, match="not available to a human actor"):
            conn.execute(  # the generic transition cannot withdraw (no reason row)
                "SELECT clinic_transition('template_version', %s, 'withdrawn', %s, %s)",
                (tv, t1, REASON),
            )
        wid = run_withdraw(conn, OVERRIDE_KEY, version, t1, REASON)

        assert _draft(conn)[1] == "withdrawn"
        assert not conn.execute("SELECT template_version_effective(%s)", (tv,)).fetchone()[0]
        with pytest.raises(TemplateError, match="not_approved"):
            PgTemplateStore(conn, deploy_profile="production").current(OVERRIDE_KEY)
        after = conn.execute(
            "SELECT id, justification, created_at FROM template_guard_overrides ORDER BY id"
        ).fetchall()
        assert after == before  # the original override rows stay exactly as they were
        sup = conn.execute(
            "SELECT count(*) FROM template_override_supersessions WHERE withdrawal_id = %s", (wid,)
        ).fetchone()[0]
        assert sup == 2
        (reason,) = conn.execute(
            "SELECT reason FROM template_approval_withdrawals WHERE id = %s", (wid,)
        ).fetchone()
        assert reason == REASON
        (details,) = conn.execute(
            "SELECT details FROM audit_log WHERE action = 'template.approval_withdrawn' "
            "AND entity_id = %s",
            (str(tv),),
        ).fetchone()
        assert details["reason"] == REASON and details["overrides_superseded"] == 2
        with pytest.raises(E.CheckViolation, match="only an approved"):
            run_withdraw(conn, OVERRIDE_KEY, version, t1, REASON)
        for sql in (
            "UPDATE template_approval_withdrawals SET reason = reason || ' x'",
            "DELETE FROM template_approval_withdrawals",
            "DELETE FROM template_override_supersessions",
        ):
            with pytest.raises(E.InsufficientPrivilege, match="append-only"):
                conn.execute(sql)
        back = "UPDATE template_versions SET state = 'approved' WHERE id = %s"
        with pytest.raises(E.InsufficientPrivilege):  # lifecycle column: functions only
            conn.execute(back, (tv,))
        conn.execute("SET ROLE clinic_owner")  # even the schema owner: withdrawn is terminal
        try:
            with pytest.raises(E.CheckViolation, match="illegal template_version transition"):
                conn.execute(back, (tv,))
        finally:
            conn.execute("RESET ROLE")
        (item,) = list_overrides(conn)
        assert item["state"] == "withdrawn" and item["withdrawal"]["reason"] == REASON
        assert all(a["superseded"] for a in item["approvers"])
        assert not item["override_valid"]


def test_h03_c9_deactivated_account_cannot_log_in_act_or_approve(settings, fresh_db) -> None:
    """Deactivation: audited with its reason, sessions revoked, actor_from_session refuses, the
    password session of the approval tools refuses, no re-activation; an override that counted
    the account stops taking effect at once."""
    from services.approval_tool.override import password_session, run_override

    _name, conn = _override_db(settings, fresh_db, "clinic_h03c9da")
    with conn:
        tv = _draft(conn)[0]
        _u1, t1 = _person(conn, "clinician", "da-1")
        u2, t2 = _person(conn, "clinician", "da-2")
        run_override(conn, OVERRIDE_KEY, t1, JUSTIFICATION, scan=_seeing_scan)
        run_override(conn, OVERRIDE_KEY, t2, JUSTIFICATION, scan=_seeing_scan)
        assert conn.execute("SELECT template_version_effective(%s)", (tv,)).fetchone()[0]

        with pytest.raises(E.CheckViolation, match="at least 20 characters"):
            conn.execute("SELECT deactivate_user('da-2', 'short', 'test-operator')")
        conn.execute(
            "SELECT deactivate_user('da-2', %s, 'test-operator')",
            ("Account was not an independent person (synthetic test).",),
        )
        assert not conn.execute("SELECT is_active FROM users WHERE id = %s", (u2,)).fetchone()[0]
        assert (
            conn.execute(
                "SELECT count(*) FROM auth_sessions WHERE user_id = %s AND revoked_at IS NULL",
                (u2,),
            ).fetchone()[0]
            == 0
        )
        (details,) = conn.execute(
            "SELECT details FROM audit_log WHERE action = 'user.deactivated' AND entity_id = %s",
            (str(u2),),
        ).fetchone()
        assert "not an independent person" in details["reason"]
        # The override counted this account: it no longer takes effect (fail closed).
        assert not conn.execute("SELECT template_version_effective(%s)", (tv,)).fetchone()[0]
        # Cannot act through any session, old or new.
        fresh = _session(conn, u2)
        for tok in (t2, fresh):
            with pytest.raises(E.InvalidAuthorizationSpecification):
                conn.execute("SELECT actor_from_session(%s)", (tok,))
            with pytest.raises(E.InvalidAuthorizationSpecification):
                conn.execute(
                    "SELECT approve_template_single_owner(%s, %s, %s)", (tv, tok, JUSTIFICATION)
                )
        with pytest.raises(SystemExit, match="authentication failed"):
            password_session(conn, "da-2", lambda _p: "synthetic-only-pw")
        with pytest.raises(E.InsufficientPrivilege, match="cannot be re-activated"):
            conn.execute("UPDATE users SET is_active = true WHERE id = %s", (u2,))
        with pytest.raises(E.CheckViolation, match="already inactive"):
            conn.execute(
                "SELECT deactivate_user('da-2', %s, 'test-operator')",
                ("A second deactivation is refused (synthetic test).",),
            )
        for sql in (
            "UPDATE user_deactivations SET reason = reason",
            "DELETE FROM user_deactivations",
        ):
            with pytest.raises(E.InsufficientPrivilege, match="append-only"):
                conn.execute(sql)


def test_h03_c9_deactivated_account_cannot_log_in(settings, test_db, factory, su) -> None:
    from fastapi.testclient import TestClient

    from services.api.main import create_app
    from tests.api.test_api import PASSWORD, _login

    with TestClient(create_app(settings, db_name=test_db)) as client:
        user = factory.user("clinician")
        token = _login(client, su, user)
        assert (
            client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        )
        (name,) = su.execute("SELECT username FROM users WHERE id = %s", (user.id,)).fetchone()
        su.execute(
            "SELECT clinic.deactivate_user(%s, %s, 'test-operator')",
            (name, "Deactivated in a synthetic login test."),
        )
        assert (
            client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
        )
        r = client.post("/auth/login", json={"username": name, "password": PASSWORD})
        assert r.status_code == 401


def test_h03_c9_two_person_command_is_retired(monkeypatch) -> None:  # noqa: ANN001
    from services.approval_tool import override as O

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    with pytest.raises(SystemExit, match="retired"):
        O.main(["--key", OVERRIDE_KEY, "--approver", "anyone"])


def test_h03_c9_new_tools_are_interactive_only(monkeypatch) -> None:  # noqa: ANN001
    from services.approval_tool import owner_override, withdraw

    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive only"):
        owner_override.main(["--key", OVERRIDE_KEY, "--approver", "x"])
    with pytest.raises(SystemExit, match="interactive only"):
        withdraw.main(
            ["--key", OVERRIDE_KEY, "--version", "2", "--approver", "x", "--reason", REASON]
        )


def test_h03_c9_only_operator_tools_use_the_0008_functions() -> None:
    """Static: the single-owner override, withdrawal and deactivation functions are used only by
    their operator tools (never by a runtime module)."""
    import re
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    pat = re.compile(r"approve_template_single_owner|withdraw_template_approval|deactivate_user\(")
    users = {
        str(p.relative_to(repo))
        for d in ("services", "apps", "eval", "scripts")
        for p in (repo / d).rglob("*")
        if p.suffix in (".py", ".ts", ".tsx", ".js")
        and "node_modules" not in p.parts
        and "dist" not in p.parts
        and pat.search(p.read_text("utf-8", errors="ignore"))
    }
    assert users == {
        "services/approval_tool/owner_override.py",
        "services/approval_tool/withdraw.py",
        "scripts/db/deactivate_user.py",
    }, users
