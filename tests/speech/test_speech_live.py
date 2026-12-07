"""Live checks of the running speech services (ADR 0025). Skipped when they are down."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.live
TOTAL_GIB = 121.7
CAP = {"clinic-asr": 0.0247, "clinic-tts": 0.0165}


def _sh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), capture_output=True, text=True, check=False, timeout=60)  # noqa: S603


@pytest.mark.parametrize("name", sorted(CAP))
def test_speech_service_healthy_offline_capped_internal(name: str) -> None:
    if shutil.which("docker") is None:
        pytest.skip("docker not available")
    if _sh("docker", "inspect", "-f", "{{.State.Running}}", name).stdout.strip() != "true":
        pytest.skip(f"{name} is not running")
    fmt = (
        "{{.State.Health.Status}}|{{json .NetworkSettings.Networks}}"
        "|{{json .NetworkSettings.Ports}}"
    )
    health, nets, ports = _sh("docker", "inspect", "-f", fmt, name).stdout.strip().split("|")
    assert health == "healthy"
    assert list(json.loads(nets)) == ["clinic-internal"] and json.loads(ports) in ({}, None)
    env = _sh("docker", "exec", name, "env").stdout
    assert "HF_HUB_OFFLINE=1" in env and "TRANSFORMERS_OFFLINE=1" in env
    probe = "import urllib.request as u;print(u.urlopen('http://127.0.0.1:8000/health').read().decode())"
    h = json.loads(_sh("docker", "exec", name, "python3", "-c", probe).stdout)
    assert h["status"] == "ok" and h["gpu_memory_utilization"] == CAP[name]
    assert h["gpu"]["peak_reserved_gib"] <= CAP[name] * TOTAL_GIB  # allocator stayed inside cap
    if name == "clinic-tts":
        assert h["gpl_modules_in_server_process"] == []  # G2P chain only in the worker process
