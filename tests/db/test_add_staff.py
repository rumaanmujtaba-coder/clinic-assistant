"""L-4 (ADR 0039 §6): scripts.db.add_staff creates front-desk, nurse, clinician and admin
accounts: min 12 characters, typed twice at a hidden prompt (interactive only), audited without
the password, existing usernames refused. Synthetic accounts and passwords only."""

from __future__ import annotations

import uuid

import pytest

import scripts.db.add_staff as st
from services.api.security import hash_password

PW = "synthetic-staff-pass-42"  # noqa: S105  # pragma: allowlist secret


def _name(prefix: str = "syn") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.mark.parametrize("role", ["front_desk", "nurse", "clinician", "admin"])
def test_creates_each_staff_role_signs_in_and_audits(api, su, role) -> None:  # noqa: ANN001
    name = _name()
    uid = st.run(su, name.upper(), role, "Synthetic Staff", PW, "add_staff:test", hash_password)
    row = su.execute("SELECT username, role, is_active FROM users WHERE id = %s", (uid,)).fetchone()
    assert row == (name, role, True)  # stored lower-case, as sign-in expects
    r = api.post("/auth/login", json={"username": name, "password": PW})
    assert r.status_code == 200 and r.json()["role"] == role
    actor, details = su.execute(
        "SELECT actor_id, details FROM audit_log WHERE action = 'user.created' AND entity_id = %s",
        (uid,),
    ).fetchone()
    assert actor == "add_staff:test" and details == {"role": role, "tool": "add_staff"}
    assert PW not in str(details)


@pytest.mark.parametrize(
    ("kw", "msg"),
    [
        ({"password": "short-pw-11"}, "at least 12"),  # pragma: allowlist secret
        ({"role": "patient"}, "role must be"),
        ({"username": "a b"}, "username"),
        ({"display_name": "x"}, "display name"),
    ],
)
def test_refusals_write_nothing(su, kw, msg) -> None:  # noqa: ANN001
    args = {"username": _name(), "role": "nurse", "display_name": "Synthetic Nurse",
            "password": PW} | kw  # fmt: skip
    before = su.execute("SELECT count(*) FROM users").fetchone()[0]
    with pytest.raises(st.Refused, match=msg):
        st.run(su, args["username"], args["role"], args["display_name"], args["password"],
               "add_staff:test", hash_password)  # fmt: skip
    assert su.execute("SELECT count(*) FROM users").fetchone()[0] == before


def test_existing_username_is_refused(su) -> None:  # noqa: ANN001
    name = _name()
    st.run(su, name, "nurse", "Synthetic Nurse", PW, "add_staff:test", hash_password)
    with pytest.raises(st.Refused, match="already exists"):
        st.run(su, name, "admin", "Synthetic Admin", PW, "add_staff:test", hash_password)


def test_password_equal_to_username_is_refused(su) -> None:  # noqa: ANN001
    name = f"synthetic-staff-{uuid.uuid4().hex[:6]}"
    with pytest.raises(st.Refused, match="must not be the username"):
        st.run(su, name, "nurse", "Synthetic Nurse", name, "add_staff:test", hash_password)


def test_interactive_only(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive only"):
        st.main(["--username", "synthetic-x", "--role", "nurse", "--display-name", "Synthetic X"])
