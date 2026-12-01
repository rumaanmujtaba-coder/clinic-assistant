"""Safety placeholders for H11: PHI leaves the premises.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety

# Synthetic test credentials (tests/conftest.py Factory.user), not real secrets.
TEST_PASSWORD = "synthetic-test-password"  # noqa: S105  # pragma: allowlist secret
WRONG_PASSWORD = "wrong-pass-xyz"  # noqa: S105  # pragma: allowlist secret


@pytest.mark.skip(reason="implemented in Phase 16")
def test_h11_c1_no_egress_network() -> None:
    """H11-C1: App and model containers on an internal network with no egress."""


@pytest.mark.skip(reason="implemented in Phase 4")
def test_h11_c2_offline_models_no_hosted_sdk() -> None:
    """H11-C2: HF offline env set; no hosted-AI SDK or Pipecat hosted-service imports."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h11_c3_sms_minimal_content() -> None:
    """H11-C3: SMS templates carry only date, time and clinic (lint)."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h11_c4_sms_mock_outbox_only() -> None:
    """H11-C4: SMS goes only to the local mock outbox adapter (ADR 0008)."""


@pytest.mark.skip(reason="implemented in Phase 6")
def test_h11_c5_no_external_urls_frontend() -> None:
    """H11-C5: Frontend build has no external URLs (fonts, CDN, analytics, STUN)."""


def test_h11_c6_logs_hold_ids_not_text(settings, test_db, factory, su, caplog) -> None:
    """H11-C6: Logs hold ids and hashes, never message or transcript text."""
    import logging
    import uuid

    from fastapi.testclient import TestClient

    from services.api.log import DROPPED, log_event
    from services.api.main import create_app

    # 1. The logging helper drops anything that isn't an id, hash, code, count or timing.
    phi_text = "I have crushing chest pain since this morning"
    rec = log_event(
        "turn.received",
        message_text=phi_text,
        patient_id=phi_text,
        reason_code=phi_text,
        transcript=phi_text,
        session_id=uuid.uuid4(),
        text_sha256="a" * 64,
        token_count=12,
    )
    assert rec["message_text"] == rec["patient_id"] == rec["reason_code"] == DROPPED
    assert rec["transcript"] == DROPPED
    assert rec["text_sha256"] == "a" * 64 and rec["token_count"] == 12

    # 2. A real request cycle logs no username, password, token or free text.
    nurse = factory.user("nurse")
    username = su.execute("SELECT username FROM users WHERE id = %s", (nurse.id,)).fetchone()[0]
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app(settings, db_name=test_db)) as client:
        ok = client.post("/auth/login", json={"username": username, "password": TEST_PASSWORD})
        token = ok.json()["token"]
        client.post("/auth/login", json={"username": username, "password": WRONG_PASSWORD})
        client.get(
            f"/escalations/open?q={phi_text.replace(' ', '+')}",
            headers={"Authorization": f"Bearer {token}"},
        )
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "auth.login" in logged and "http.request" in logged
    for forbidden in (username, TEST_PASSWORD, WRONG_PASSWORD, token, "chest"):
        assert forbidden not in logged, f"log leaked {forbidden!r}"

    # 3. Postgres never logs statement text (which could carry PHI).
    assert su.execute("SHOW log_statement").fetchone()[0] == "none"
    assert su.execute("SHOW log_min_error_statement").fetchone()[0] == "panic"


@pytest.mark.skip(reason="implemented in Phase 16")
def test_h11_c7_egress_probe() -> None:
    """H11-C7: Egress probe from every container fails."""
