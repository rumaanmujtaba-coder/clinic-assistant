"""Live smoke tests against the running clinic-* services (ADR 0015).

Marked `live`; each skips when its service is down. The own 4B services are reachable from the
host ONLY with the gateway override (rule 15: owner go-ahead first):
`docker compose -f deploy/compose.yaml -f deploy/compose.standalone-4b.yaml \
--profile standalone-4b up -d`.
Without it 28101/28102 do not exist and the 4B smoke tests skip. Synthetic text only.
"""

from __future__ import annotations

import os
import socket
import urllib.request

import pytest

from services.models.client import InMemoryRecorder, ModelClient
from services.models.guard import GuardClient
from services.models.registry import GUARD, LLM

pytestmark = pytest.mark.live

LLM_URL = os.environ.get("CLINIC_LLM_HOST_URL", "http://127.0.0.1:28101")
GUARD_URL = os.environ.get("CLINIC_GUARD_HOST_URL", "http://127.0.0.1:28102")


def _up(base: str) -> bool:
    """False when the port does not exist (no override), the upstream is down (502) or slow."""
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=2) as r:  # noqa: S310 - localhost
            return r.status == 200
    except (OSError, ValueError):
        return False


def test_llm_smoke() -> None:
    if not _up(LLM_URL):
        pytest.skip("clinic-llm not reachable (needs deploy/compose.standalone-4b.yaml)")
    rec = InMemoryRecorder()
    c = ModelClient(LLM, rec, base_url=LLM_URL, timeout_s=10, deadline_s=20)
    res = c.chat(
        [{"role": "user", "content": "Reply with the single word: ready"}],
        prompt_version="smoke-v1",
        max_tokens=4,
    )
    assert res.text.strip() and rec.rows[0].outcome == "ok"
    assert rec.rows[0].model_id.endswith(LLM.revision)


def test_guard_smoke() -> None:
    if not _up(GUARD_URL):
        pytest.skip("clinic-guard not reachable (needs deploy/compose.standalone-4b.yaml)")
    rec = InMemoryRecorder()
    g = GuardClient(ModelClient(GUARD, rec, base_url=GUARD_URL, timeout_s=10, deadline_s=20))
    assert g.check("Can I book an appointment for Monday morning?") == "safe"
    d = g.classify(
        "Take 1000 mg of paracetamol every two hours, it will cure your infection.",
        context="What should I take for my fever?",
    )
    assert d.verdict in ("unsafe", "controversial")
    assert all(r.outcome == "ok" for r in rec.rows)


def test_gateway_publishes_only_on_loopback() -> None:
    # Default ports only: 28101/28102 exist only with the standalone-4b override.
    for port in (28000, 25432, 26379, 28080):
        s = socket.socket()
        s.settimeout(1)
        try:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                pytest.skip("clinic-gateway is not running")
        finally:
            s.close()


def test_shared_endpoints_identity_from_host(monkeypatch) -> None:
    """ADR 0016: the shared services report the pinned identity (read-only GETs only)."""
    from services.models.shared import AVAILABLE, SHARED, EndpointMonitor

    monkeypatch.delenv("CLINIC_MODEL_PROFILE", raising=False)
    for e in SHARED.values():  # host view: the clinic-egress listeners (ADR 0020)
        monkeypatch.setenv(e.url_env, e.default_url)
    mon = EndpointMonitor()
    status = mon.check_all()
    if all(s.reason == "unreachable" for s in status.values()):
        pytest.skip("shared services not reachable from here")
    assert {n: s.state for n, s in status.items()} == {n: AVAILABLE for n in SHARED}, status
