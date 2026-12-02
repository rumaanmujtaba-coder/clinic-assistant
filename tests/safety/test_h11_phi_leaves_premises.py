"""Safety placeholders for H11: PHI leaves the premises.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety

# Synthetic test credentials (tests/conftest.py Factory.user), not real secrets.
TEST_PASSWORD = "synthetic-test-password"  # noqa: S105  # pragma: allowlist secret
WRONG_PASSWORD = "wrong-pass-xyz"  # noqa: S105  # pragma: allowlist secret


def test_h11_c1_no_egress_network() -> None:
    """H11-C1: App and model containers on an internal network with no egress.

    Brought forward from Phase 16 to Phase 4 (owner request, ADR 0015)."""
    import re

    from tests.serving.compose_facts import REPO, compose

    c = compose()
    nets = c["networks"]
    assert nets["clinic-internal"]["internal"] is True
    assert "internal" not in nets["clinic-edge"] or nets["clinic-edge"]["internal"] is False
    for name, svc in c["services"].items():
        if name == "gateway":
            assert sorted(svc["networks"]) == ["clinic-edge", "clinic-internal"]
            for port in svc["ports"]:
                assert str(port).startswith("127.0.0.1:"), port  # loopback only
            continue
        assert svc["networks"] == ["clinic-internal"], name  # nothing else, ever
        assert "ports" not in svc, f"{name} publishes a port; only the gateway may"
        assert svc.get("network_mode") is None, name
    # The gateway forwards only to clinic-* services on the internal network.
    conf = (REPO / "deploy" / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    targets = re.findall(r"set \$\w+ (?:http://)?([\w.-]+):\d+;", conf)
    assert targets and all(t.startswith("clinic-") for t in targets), targets
    assert "resolver 127.0.0.11" in conf  # Docker's embedded DNS only


def test_h11_c2_offline_models_no_hosted_sdk() -> None:
    """H11-C2: HF offline env set; no hosted-AI SDK or Pipecat hosted-service imports."""
    import re

    from tests.serving.compose_facts import REPO, compose, gpu_services

    services = gpu_services(compose())
    assert set(services) >= {"llm", "guard"}
    for name, svc in services.items():
        env = svc["environment"]
        for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
            assert env.get(var) == "1", (name, var)
        assert env.get("VLLM_NO_USAGE_STATS") == "1" and env.get("DO_NOT_TRACK") == "1", name
        assert env.get("HF_HUB_DISABLE_TELEMETRY") == "1", name
    assert compose()["services"]["backend"]["environment"]["HF_HUB_OFFLINE"] == "1"

    hosted = re.compile(
        r"^\s*(?:from|import)\s+(openai|anthropic|google\.generativeai|google\.genai|cohere|"
        r"mistralai|groq|together|replicate|deepgram|elevenlabs|assemblyai|langchain_openai|"
        r"pipecat\.services\.(?!silero|whisper|kokoro)\w+)",
        re.M,
    )
    offenders = []
    for root in ("services", "apps", "scripts"):
        for path in (REPO / root).rglob("*.py"):
            if hosted.search(path.read_text(encoding="utf-8", errors="replace")):
                offenders.append(str(path.relative_to(REPO)))
    assert offenders == []
    deps = (REPO / "pyproject.toml").read_text(encoding="utf-8").lower()
    for sdk in ("openai", "anthropic", "google-generativeai", "google-genai", "cohere"):
        assert f'"{sdk}' not in deps, sdk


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


EGRESS_PROBE_IMAGE = (
    "alpine@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf"
)
# Every service on clinic-internal. The gateway is the one container with an external route
# (residual risk, ADR 0015): it is not probed here; its config test is H11-C1.
PROBED = ("clinic-llm", "clinic-guard", "clinic-postgres", "clinic-valkey", "clinic-backend")


@pytest.mark.live
@pytest.mark.parametrize("container", PROBED)
def test_h11_c7_egress_probe(container: str) -> None:
    """H11-C7: Egress probe from every container fails.

    A pinned alpine joins the service container's network namespace (so it sees exactly the
    service's interfaces and routes) and tries DNS for pypi.org, TCP to a pypi.org address and to
    1.1.1.1:443, and HTTPS to pypi.org. All must fail. Positive control: the same probe MUST
    reach clinic-postgres:5432 on the internal network, so "blocked" is not a broken probe.
    Skipped when Docker or the container is not running (start the stack first)."""
    import shutil
    import subprocess

    if shutil.which("docker") is None:
        pytest.skip("docker not available")
    state = subprocess.run(  # noqa: S603
        ["docker", "inspect", "-f", "{{.State.Running}}", container],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    if state.stdout.strip() != "true":
        pytest.skip(f"{container} is not running")
    script = (
        "nslookup pypi.org >/dev/null 2>&1 && echo dns=REACHED || echo dns=blocked; "
        "nc -z -w 3 151.101.0.223 443 >/dev/null 2>&1 "
        "&& echo pypi_ip=REACHED || echo pypi_ip=blocked; "
        "nc -z -w 3 1.1.1.1 443 >/dev/null 2>&1 && echo cf=REACHED || echo cf=blocked; "
        "wget -T 4 -q -O /dev/null https://pypi.org/simple/ >/dev/null 2>&1 "
        "&& echo https=REACHED || echo https=blocked; "
        "nc -z -w 3 clinic-postgres 5432 >/dev/null 2>&1 && echo peer=ok || echo peer=FAIL"
    )
    probe = subprocess.run(  # noqa: S603
        ["docker", "run", "--rm", "--name", f"clinic-egress-probe-{container[7:]}",  # noqa: S607
         "--network", f"container:{container}", EGRESS_PROBE_IMAGE, "sh", "-c", script],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )  # fmt: skip
    out = dict(line.split("=", 1) for line in probe.stdout.split() if "=" in line)
    assert out.get("peer") == "ok", f"probe broken (positive control failed): {probe.stdout!r}"
    for k in ("dns", "pypi_ip", "cf", "https"):
        assert out.get(k) == "blocked", f"{container} reached the outside: {k} ({probe.stdout!r})"
