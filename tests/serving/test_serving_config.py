"""Static checks of the Phase 4 serving config (ADR 0015). No Docker needed."""

from __future__ import annotations

import pytest

from services.models import budget
from services.models.registry import SERVED
from tests.serving.compose_facts import REPO, arg, compose, default, gpu_services, manifest_selected

TOTAL_GIB = 121.7


def test_served_models_are_the_manifest_pins_and_match_compose() -> None:
    pins = manifest_selected()
    c = compose()
    for name, m in SERVED.items():
        assert pins.get(m.repo_id) == m.revision, m.repo_id
        svc = c["services"][name]
        cmd = [str(x) for x in svc["command"]]
        assert cmd[0] == m.repo_id and arg(cmd, "--revision") == m.revision
        assert arg(cmd, "--served-model-name") == m.served_name
        assert svc["container_name"] == f"clinic-{name}"


def vllm_services() -> dict[str, dict]:
    """GPU services served by vLLM (the speech services: tests/serving/test_speech_config.py)."""
    return {n: s for n, s in gpu_services(compose()).items() if s["image"] == "clinic-vllm:0.27.1"}


def test_gpu_services_are_vllm_or_the_speech_services() -> None:
    assert set(gpu_services(compose())) - set(vllm_services()) == {"asr", "tts"}


def test_gpu_services_use_the_pinned_image_and_the_models_profile() -> None:
    for name, svc in vllm_services().items():
        assert svc["image"] == "clinic-vllm:0.27.1", name
        # never by a plain `up` (ADR 0016): own 4B models, or the standalone cold-deploy profile
        assert svc["profiles"] == (
            ["standalone"] if name in {"chat", "embed", "rerank"} else ["standalone-4b"]
        ), name
        assert svc["restart"] == "no", name  # never auto-restarted (ADR 0016)
        env = svc["environment"]
        assert env["VLLM_USE_DEEP_GEMM"] == "0", name  # GB10 (ADR 0004)
        assert "--enforce-eager" in [str(x) for x in svc["command"]], name


def test_gpu_util_matches_the_documented_gpu_cap() -> None:
    utils = {n: float(arg(s["command"], "--gpu-memory-utilization")) for n, s in
             vllm_services().items()}  # fmt: skip
    # ADR 0015: LLM 7.0 GiB, guard 8.76 GiB of vLLM-accounted GPU memory.
    # ADR 0016 §6 / ADR 0017 (standalone profile, dedicated host, own budget): chat 36.5 GiB,
    # embed and rerank 3.65 GiB each.
    assert utils == {"llm": 0.0575, "guard": 0.0720, "chat": 0.30, "embed": 0.03, "rerank": 0.03}
    assert round((utils["llm"] + utils["guard"]) * TOTAL_GIB, 1) <= 16.0


def test_pool_caps_in_compose_equal_the_budget_module() -> None:
    for name, svc in gpu_services(compose()).items():
        cap = float(default(svc["environment"]["CLINIC_POOL_CAP_GIB"]))
        assert cap == budget.POOL_CAP_GIB[f"clinic-{name}"]
        assert svc["environment"]["CLINIC_HEADROOM_GIB"] == str(int(budget.HEADROOM_GIB))


def test_guard_never_uses_fp8_kv_cache() -> None:
    """fp8 KV flipped 2 borderline replies to Safe on the DEV re-check (ADR 0015)."""
    cmd = compose()["services"]["guard"]["command"]
    assert arg(cmd, "--kv-cache-dtype") == "auto"


def test_hf_cache_is_mounted_read_only() -> None:
    for name, svc in gpu_services(compose()).items():
        hub = [v for v in svc["volumes"] if "/root/.cache/huggingface/hub" in v]
        assert hub and all(v.endswith(":ro") for v in hub), name


def test_entrypoint_and_warmup_are_mounted_read_only_and_exist() -> None:
    for svc in gpu_services(compose()).values():
        assert svc["entrypoint"] == ["/bin/bash", "/opt/clinic/entrypoint.sh"]
        assert "./vllm/entrypoint.sh:/opt/clinic/entrypoint.sh:ro" in svc["volumes"]
        assert "test -f /tmp/clinic-ready" in " ".join(svc["healthcheck"]["test"])
    for svc in vllm_services().values():
        assert "./vllm/warmup.py:/opt/clinic/warmup.py:ro" in svc["volumes"]
    assert (REPO / "deploy/vllm/entrypoint.sh").exists()
    assert (REPO / "deploy/vllm/warmup.py").exists()


@pytest.mark.parametrize(
    ("running", "plan"),
    [
        (["clinic-guard", "clinic-llm"], ["clinic-llm", "clinic-guard"]),
        (["clinic-guard", "x-unknown", "clinic-asr"], ["x-unknown", "clinic-asr", "clinic-guard"]),
    ],
)
def test_unload_plan(running, plan) -> None:
    assert budget.unload_plan(running) == plan
