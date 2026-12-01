"""FastAPI skeleton: /health, login (argon2id + session tokens), RBAC, escalation resolution."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from services.api.main import create_app
from services.api.security import hash_password, verify_password

# Synthetic test credentials (tests/conftest.py Factory.user), not real secrets.
PASSWORD = "synthetic-test-password"  # noqa: S105  # pragma: allowlist secret
WRONG = "nope"  # noqa: S105  # pragma: allowlist secret


@pytest.fixture
def client(settings, test_db) -> Iterator[TestClient]:
    with TestClient(create_app(settings, db_name=test_db)) as c:
        yield c


def _login(client: TestClient, su, actor) -> str:
    username = su.execute("SELECT username FROM users WHERE id = %s", (actor.id,)).fetchone()[0]
    r = client.post("/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def test_health(client) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "ok", "valkey": "ok"}


def test_argon2id_hashing() -> None:
    h = hash_password("x-synthetic")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "x-synthetic") and not verify_password(h, "wrong")
    assert not verify_password(None, "x-synthetic")


def test_login_me_logout(client, factory, su) -> None:
    nurse = factory.user("nurse")
    token = _login(client, su, nurse)
    stored = su.execute(
        "SELECT count(*) FROM auth_sessions WHERE token_sha256 = encode(sha256(%s::bytea), 'hex')",
        (token.encode(),),
    ).fetchone()[0]
    assert stored == 1
    assert (
        su.execute(
            "SELECT count(*) FROM auth_sessions WHERE token_sha256 = %s", (token,)
        ).fetchone()[0]
        == 0
    )
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["role"] == "nurse"
    assert (
        client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"}).status_code == 204
    )
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_bad_credentials(client, factory, su) -> None:
    nurse = factory.user("nurse")
    username = su.execute("SELECT username FROM users WHERE id = %s", (nurse.id,)).fetchone()[0]
    assert (
        client.post("/auth/login", json={"username": username, "password": WRONG}).status_code
        == 401
    )
    assert (
        client.post("/auth/login", json={"username": "nobody", "password": "x"}).status_code == 401
    )
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer forged"}).status_code == 401


def test_rbac_and_escalation_resolution(client, factory, su, worker_conn) -> None:
    from tests.db.test_escalations import raise_escalation

    esc = raise_escalation(worker_conn, factory.patient())
    headers = {
        r: {"Authorization": f"Bearer {_login(client, su, factory.user(r))}"}
        for r in ("patient", "front_desk", "nurse", "clinician", "admin")
    }

    for role in ("patient", "admin"):
        assert client.get("/escalations/open", headers=headers[role]).status_code == 403
    for role in ("front_desk", "nurse", "clinician"):
        r = client.get("/escalations/open", headers=headers[role])
        assert r.status_code == 200 and str(esc) in {e["id"] for e in r.json()}

    body = {"reason": "Phoned patient; attended ED."}
    for role in ("patient", "front_desk", "nurse", "admin"):
        assert (
            client.post(f"/escalations/{esc}/resolve", json=body, headers=headers[role]).status_code
            == 403
        )
    r = client.post(f"/escalations/{esc}/resolve", json=body, headers=headers["clinician"])
    assert r.status_code == 200
    assert (
        client.post(
            f"/escalations/{esc}/resolve", json=body, headers=headers["clinician"]
        ).status_code
        == 409
    )
    open_ids = {e["id"] for e in client.get("/escalations/open", headers=headers["nurse"]).json()}
    assert str(esc) not in open_ids
