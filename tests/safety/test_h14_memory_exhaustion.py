"""Safety placeholders for H14: Memory-budget exhaustion on the shared machine.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import pytest

pytestmark = pytest.mark.safety


def test_h14_c1_explicit_caps_every_service() -> None:
    """H14-C1: Every GPU service has an explicit cap; a compose service without one fails
    review."""
    from tests.serving.compose_facts import arg, compose, default, gpu_services

    c = compose()
    gpu = gpu_services(c)
    assert set(gpu) >= {"llm", "guard"}
    for name, svc in gpu.items():
        util = arg(svc["command"], "--gpu-memory-utilization")
        assert util is not None and 0 < float(util) <= 0.12, (name, util)  # <= ~14.6 GiB
        assert arg(svc["command"], "--max-model-len") is not None, name
        assert arg(svc["command"], "--max-num-seqs") is not None, name
        assert float(default(svc["environment"]["CLINIC_POOL_CAP_GIB"])) > 0, name
    for name, svc in c["services"].items():  # every container: host-memory cap, no swap
        assert "mem_limit" in svc and svc.get("memswap_limit") == svc["mem_limit"], name


def test_h14_c2_startup_preflight(tmp_path) -> None:
    """H14-C2: Startup preflight: refuse to start if MemAvailable < cap + 6 GiB."""
    from tests.serving.compose_facts import compose, gpu_services
    from tests.serving.test_preflight import OFFLINE, run

    refused = run(tmp_path, {**OFFLINE, "CLINIC_POOL_CAP_GIB": "100000"})
    assert refused.returncode == 75 and "VLLM-STARTED" not in refused.stdout
    ok = run(tmp_path, {**OFFLINE, "CLINIC_POOL_CAP_GIB": "0.01", "CLINIC_HEADROOM_GIB": "0"})
    assert ok.returncode == 0 and "VLLM-STARTED" in ok.stdout
    for name, svc in gpu_services(compose()).items():  # wired in, with the 6 GiB headroom
        assert svc["entrypoint"] == ["/bin/bash", "/opt/clinic/entrypoint.sh"], name
        assert svc["environment"]["CLINIC_HEADROOM_GIB"] == "6", name


def test_h14_c3_unload_order_guard_last() -> None:
    """H14-C3: Unload order under pressure with the guard last."""
    from services.models.budget import UNLOAD_ORDER, unload_plan

    assert UNLOAD_ORDER[-1] == "clinic-guard"
    assert UNLOAD_ORDER.index("clinic-llm") < UNLOAD_ORDER.index("clinic-guard")
    everything = [*UNLOAD_ORDER, "clinic-something-new"]
    assert unload_plan(list(reversed(everything)))[-1] == "clinic-guard"


@pytest.mark.skip(reason="implemented in Phase 13")
def test_h14_c4_memory_alerts() -> None:
    """H14-C4: Alerts: MemAvailable < 8 GiB, swap growth, service > 95 % of cap."""
