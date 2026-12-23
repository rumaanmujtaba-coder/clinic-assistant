"""Owner item A-7 (2026-12-23): the development-only bulk clean-up command
(scripts.db.close_escalations). Dry run writes nothing; --apply closes only OPEN escalations raised
before the date, each through clinic.resolve_escalation() (its own resolution row + its own
audit entry; the escalation rows never change, rule 2); refused in production, for a
non-clinician / inactive account, a wrong password and an empty reason. Synthetic data only;
escalations are dated around 2000, each test in its own EARLIER 60-day window (the test database is
shared by the session), so no other row is ever in range."""

from __future__ import annotations

import datetime as dt
import itertools

import pytest

from scripts.db.close_escalations import Refused, run

PW = "synthetic-test-password"  # the conftest Factory's synthetic password
TZ = dt.timezone(dt.timedelta(hours=5))
_window = itertools.count()


def _esc(conn, severity: str, when: dt.datetime, channel: str = "chat"):  # noqa: ANN001, ANN202
    return conn.execute(
        "INSERT INTO escalations (channel, source, severity, reason_codes, raised_by_service, "
        "raised_at) VALUES (%s, 'rules', %s, ARRAY['synthetic.test'], 'turn_engine', %s) "
        "RETURNING id",
        (channel, severity, when),
    ).fetchone()[0]


def _snap(su, eid):  # noqa: ANN001, ANN202
    return su.execute("SELECT to_jsonb(e) FROM escalations e WHERE id = %s", (eid,)).fetchone()


def _username(su, uid) -> str:  # noqa: ANN001
    return su.execute("SELECT username FROM users WHERE id = %s", (uid,)).fetchone()[0]


def _at(day: dt.date, delta_days: int, h: int = 9, m: int = 0) -> dt.datetime:
    return dt.datetime.combine(day + dt.timedelta(days=delta_days), dt.time(h, m), TZ)


@pytest.fixture
def rows(su, factory):  # noqa: ANN001, ANN201
    # every test gets an earlier window than the previous one: leftovers are never in range
    before = dt.date(2000, 6, 1) - dt.timedelta(days=60 * next(_window))
    doc = factory.user("clinician")
    old1 = _esc(su, "emergency", _at(before, -30))
    old2 = _esc(su, "review", _at(before, -1, 23, 59), channel="voice")
    already = _esc(su, "urgent", _at(before, -29))
    after = _esc(su, "urgent", _at(before, 0, 0, 0))  # on the date itself: kept
    su.execute(
        "INSERT INTO escalation_resolutions (escalation_id, resolved_by, reason) "
        "VALUES (%s, %s, 'closed earlier')",
        (already, doc.id),
    )
    return {"doc": doc, "user": _username(su, doc.id), "old": [old1, old2], "already": already,
            "after": after, "before": before}  # fmt: skip


def _counts(su, ids):  # noqa: ANN001, ANN202
    res = su.execute(
        "SELECT count(*) FROM escalation_resolutions WHERE escalation_id = ANY(%s)", (ids,)
    ).fetchone()[0]
    aud = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'escalation.resolved' "
        "AND entity_id = ANY(%s)",
        ([str(i) for i in ids],),
    ).fetchone()[0]
    return res, aud


def _run(su, rows, **kw):  # noqa: ANN001, ANN202
    out: list[str] = []
    args = {"before": rows["before"], "reason": "dev clean-up after manual testing",
            "clinician": rows["user"], "apply": False, "deploy_profile": "dev",
            "read_password": lambda _p: PW, "out": out.append}  # fmt: skip
    args.update(kw)
    return run(su, **args), "\n".join(out)


def test_dry_run_lists_and_writes_nothing(su, rows) -> None:  # noqa: ANN001
    snaps = {e: _snap(su, e) for e in rows["old"]}
    asked: list[str] = []
    n, out = _run(su, rows, read_password=lambda p: asked.append(p) or PW)
    assert n == 0 and asked == []  # no password asked, nothing written
    for e in rows["old"]:
        assert str(e) in out
    assert str(rows["already"]) not in out and str(rows["after"]) not in out
    assert "dry run" in out and "synthetic.test" not in out
    assert _counts(su, rows["old"]) == (0, 0)
    assert {e: _snap(su, e) for e in snaps} == snaps


@pytest.mark.safety
def test_apply_closes_only_open_before_date_each_audited(su, rows) -> None:  # noqa: ANN001
    ids = [*rows["old"], rows["already"], rows["after"]]
    snaps = {e: _snap(su, e) for e in ids}
    n, out = _run(su, rows, apply=True)
    assert n == 2
    # one resolution row + one audit entry per closed escalation, by the named clinician
    for e in rows["old"]:
        r = su.execute(
            "SELECT resolved_by, reason FROM escalation_resolutions WHERE escalation_id = %s",
            (e,),
        ).fetchall()
        assert r == [(rows["doc"].id, "dev clean-up after manual testing")]
        assert _counts(su, [e]) == (1, 1)
        assert su.execute(
            "SELECT actor_id FROM audit_log WHERE action = 'escalation.resolved' "
            "AND entity_id = %s",
            (str(e),),
        ).fetchone()[0] == str(rows["doc"].id)
    # the one already closed keeps its single resolution; the one on the date stays open
    assert su.execute("SELECT count(*) FROM escalation_resolutions WHERE escalation_id = %s",
                      (rows["already"],)).fetchone()[0] == 1  # fmt: skip
    assert su.execute("SELECT is_open FROM escalation_status WHERE id = %s",
                      (rows["after"],)).fetchone()[0] is True  # fmt: skip
    # escalation rows themselves are unchanged
    assert {e: _snap(su, e) for e in ids} == snaps
    # the tool's session exists (audited auth.login with the tool) and is revoked afterwards
    tool_sessions = su.execute(
        "SELECT s.revoked_at IS NOT NULL FROM auth_sessions s WHERE s.user_id = %s "
        "AND s.id::text IN (SELECT entity_id FROM audit_log WHERE action = 'auth.login' "
        "AND details->>'tool' = 'close_escalations')",
        (rows["doc"].id,),
    ).fetchall()
    assert tool_sessions == [(True,)]
    # a second run finds nothing to close
    assert _run(su, rows, apply=True)[0] == 0


def test_refused_in_production(su, rows) -> None:  # noqa: ANN001
    with pytest.raises(Refused, match="production"):
        _run(su, rows, apply=True, deploy_profile="production")
    with pytest.raises(Refused, match="production"):
        _run(su, rows, deploy_profile="production")
    assert _counts(su, rows["old"]) == (0, 0)


@pytest.mark.parametrize("role", ["front_desk", "nurse", "admin"])
def test_refused_for_a_non_clinician(su, rows, factory, role) -> None:  # noqa: ANN001
    who = factory.user(role)
    with pytest.raises(Refused, match="not an active clinician"):
        _run(su, rows, apply=True, clinician=_username(su, who.id))
    assert _counts(su, rows["old"]) == (0, 0)


def test_refused_for_inactive_unknown_wrong_password_and_empty_reason(su, rows, factory) -> None:  # noqa: ANN001, E501
    gone = factory.user("clinician")
    su.execute("UPDATE users SET is_active = false WHERE id = %s", (gone.id,))
    with pytest.raises(Refused, match="not an active clinician"):
        _run(su, rows, apply=True, clinician=_username(su, gone.id))
    with pytest.raises(Refused, match="not an active clinician"):
        _run(su, rows, apply=True, clinician="no-such-user")
    with pytest.raises(Refused, match="wrong password"):
        _run(su, rows, apply=True, read_password=lambda _p: "not-the-password")
    for reason in ("", "   ", " x "):
        with pytest.raises(Refused, match="reason"):
            _run(su, rows, apply=True, reason=reason)
    assert _counts(su, rows["old"]) == (0, 0)
