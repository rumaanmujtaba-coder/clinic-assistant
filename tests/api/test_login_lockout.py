"""L-2 (ADR 0039 §5): staff login lockout, counted from the append-only audit log.
Synthetic accounts only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from services.api.auth import LOCK_AFTER
from services.api.main import create_app

PASSWORD = "synthetic-test-password"  # noqa: S105  # pragma: allowlist secret
WRONG = "synthetic-wrong-pass"  # noqa: S105  # pragma: allowlist secret


@pytest.fixture
def client(settings, test_db) -> Iterator[TestClient]:
    with TestClient(create_app(settings, db_name=test_db)) as c:
        yield c


def _username(su, user) -> str:  # noqa: ANN001
    return su.execute("SELECT username FROM users WHERE id = %s", (user.id,)).fetchone()[0]


def _try(client, name, pw):  # noqa: ANN001, ANN202
    return client.post("/auth/login", json={"username": name, "password": pw})


def test_locked_after_repeated_failures_even_with_the_right_password(client, factory, su) -> None:  # noqa: ANN001
    name = _username(su, factory.user("nurse"))
    for _ in range(LOCK_AFTER):
        assert _try(client, name, WRONG).status_code == 401
    r = _try(client, name, PASSWORD)
    assert r.status_code == 429 and r.json()["detail"] == "locked"
    assert int(r.headers["Retry-After"]) == 900
    n = su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'auth.login_locked' AND entity_id = "
        "(SELECT id::text FROM users WHERE username = %s)",
        (name,),
    ).fetchone()[0]
    assert n == 1
    # nothing in the audit log carries the username or the password
    rows = su.execute(
        "SELECT details::text FROM audit_log WHERE action LIKE 'auth.login%%' "
        "ORDER BY seq DESC LIMIT 10"
    ).fetchall()
    assert not any(name in r[0] or WRONG in r[0] for r in rows)


def test_fewer_failures_do_not_lock_and_a_success_resets_the_count(client, factory, su) -> None:  # noqa: ANN001
    name = _username(su, factory.user("clinician"))
    for _ in range(LOCK_AFTER - 1):
        assert _try(client, name, WRONG).status_code == 401
    assert _try(client, name, PASSWORD).status_code == 200
    for _ in range(LOCK_AFTER - 1):
        assert _try(client, name, WRONG).status_code == 401
    assert _try(client, name, PASSWORD).status_code == 200


def test_unknown_usernames_lock_the_same_way(client) -> None:  # noqa: ANN001
    name = f"synthetic-nobody-{uuid.uuid4().hex[:8]}"
    codes = [_try(client, name, WRONG).status_code for _ in range(LOCK_AFTER + 1)]
    assert codes == [401] * LOCK_AFTER + [429]


def test_old_failures_and_a_password_reset_unlock(client, factory, su) -> None:  # noqa: ANN001
    user = factory.user("front_desk")
    name = _username(su, user)
    for _ in range(LOCK_AFTER):
        _try(client, name, WRONG)
    assert _try(client, name, PASSWORD).status_code == 429
    # A password reset (audited by scripts/db/reset_password.py) starts the count again.
    su.execute(
        "INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details) "
        "VALUES ('system', 'reset_password:test', 'user.password_reset', 'user', %s, %s)",
        (str(user.id), Jsonb({"role": "front_desk", "sessions_revoked": 0})),
    )
    assert _try(client, name, PASSWORD).status_code == 200


def test_lockout_indexes_exist(su) -> None:  # noqa: ANN001
    names = {
        r[0]
        for r in su.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'audit_log'"
        ).fetchall()
    }
    assert {
        "audit_log_login_failed_idx",
        "audit_log_login_ok_idx",
        "audit_log_password_reset_idx",
    } <= names
