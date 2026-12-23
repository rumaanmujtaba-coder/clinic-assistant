"""Owner item A-13 (2026-12-23, ADR 0037): the owner-run staff password reset
(scripts.db.reset_password). Min 12 characters, typed twice at a hidden prompt (interactive only),
every session of the account revoked, audited without the password, deactivated accounts refused.
Synthetic accounts and passwords only."""

from __future__ import annotations

import pytest

import scripts.db.reset_password as rp
from services.api.security import hash_password, verify_password

NEW = "synthetic-new-password-42"
OLD = "synthetic-test-password"  # the conftest Factory's synthetic password


def _username(su, uid) -> str:  # noqa: ANN001
    return su.execute("SELECT username FROM users WHERE id = %s", (uid,)).fetchone()[0]


@pytest.mark.parametrize("role", ["front_desk", "nurse", "clinician", "admin"])
def test_reset_sets_the_password_revokes_every_session_and_audits(api, su, factory, role) -> None:  # noqa: ANN001
    actor = factory.user(role)
    name = _username(su, actor.id)
    h = {"Authorization": f"Bearer {actor.token}"}
    assert api.get("/auth/me", headers=h).status_code == 200
    second = api.post("/auth/login", json={"username": name, "password": OLD})
    assert second.status_code == 200
    n = rp.run(su, name, NEW, "reset_password:test-operator", hash_password)
    assert n == 2  # the factory session and the login: both revoked
    assert api.get("/auth/me", headers=h).status_code == 401
    h2 = {"Authorization": f"Bearer {second.json()['token']}"}
    assert api.get("/auth/me", headers=h2).status_code == 401
    assert api.post("/auth/login", json={"username": name, "password": OLD}).status_code == 401
    assert api.post("/auth/login", json={"username": name, "password": NEW}).status_code == 200
    stored = su.execute("SELECT password_hash FROM users WHERE id = %s", (actor.id,)).fetchone()[0]
    assert verify_password(stored, NEW)
    action, actor_id, details = su.execute(
        "SELECT action, actor_id, details FROM audit_log WHERE action = 'user.password_reset' "
        "AND entity_id = %s",
        (str(actor.id),),
    ).fetchone()
    assert actor_id == "reset_password:test-operator"
    assert details == {"role": role, "sessions_revoked": 2}
    assert NEW not in str(details) and stored not in str(details)  # never the password or hash


def test_reset_refuses_short_unknown_and_deactivated_accounts(su, factory) -> None:  # noqa: ANN001
    actor = factory.user("front_desk")
    name = _username(su, actor.id)
    before = su.execute("SELECT password_hash FROM users WHERE id = %s", (actor.id,)).fetchone()
    with pytest.raises(rp.Refused, match="at least 12"):
        rp.run(su, name, "short-pw-11", "op", hash_password)
    with pytest.raises(rp.Refused, match="unknown"):
        rp.run(su, "no-such-user-xyz", NEW, "op", hash_password)
    su.execute(
        "SELECT clinic.deactivate_user(%s, %s, 'test-operator')",
        (name, "Synthetic test: account left the clinic."),
    )
    with pytest.raises(rp.Refused, match="deactivated"):
        rp.run(su, name, NEW, "op", hash_password)
    after = su.execute("SELECT password_hash FROM users WHERE id = %s", (actor.id,)).fetchone()
    assert after == before  # nothing changed
    assert (
        su.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'user.password_reset' "
            "AND entity_id = %s",
            (str(actor.id),),
        ).fetchone()[0]
        == 0
    )


def test_main_is_interactive_only_and_needs_the_same_password_twice(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(rp.sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit, match="interactive only"):
        rp.main(["--username", "anyone"])

    class Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(rp.sys, "stdin", Tty())
    monkeypatch.setattr(rp.sys, "stdout", Tty())
    typed = iter(["synthetic-first-pass", "synthetic-other-pass"])
    monkeypatch.setattr(rp.getpass, "getpass", lambda prompt="": next(typed))
    with pytest.raises(SystemExit, match="differ"):
        rp.main(["--username", "anyone"])
