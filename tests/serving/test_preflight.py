"""deploy/vllm/entrypoint.sh preflight (H14-C2, H14-C1, H11-C2) against the real /proc/meminfo.

`vllm` and `python3` are replaced by stubs on PATH, so nothing is served."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.serving.compose_facts import REPO

ENTRY = REPO / "deploy" / "vllm" / "entrypoint.sh"
OFFLINE = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
ARGS = ["Qwen/x", "--gpu-memory-utilization", "0.05"]


def run(tmp_path: Path, env: dict, args: list[str] = ARGS) -> subprocess.CompletedProcess:
    stubs = tmp_path / "bin"
    stubs.mkdir(exist_ok=True)
    for name, body in {"vllm": 'echo "VLLM-STARTED $*"', "python3": "exit 0"}.items():
        p = stubs / name
        p.write_text(f"#!/bin/sh\n{body}\n")
        p.chmod(0o755)
    full = {"PATH": f"{stubs}:/usr/bin:/bin", **env}
    return subprocess.run(  # noqa: S603
        ["/bin/bash", str(ENTRY), *args],  # noqa: S607
        env=full,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def test_refuses_when_mem_available_is_below_cap_plus_headroom(tmp_path) -> None:
    r = run(tmp_path, {**OFFLINE, "CLINIC_POOL_CAP_GIB": "100000"})
    assert r.returncode == 75 and "VLLM-STARTED" not in r.stdout
    assert "REFUSED: MemAvailable" in r.stderr


def test_headroom_counts(tmp_path) -> None:
    avail = int(next(x for x in Path("/proc/meminfo").read_text().splitlines()
                     if x.startswith("MemAvailable")).split()[1]) / 1048576  # fmt: skip
    r = run(tmp_path, {**OFFLINE, "CLINIC_POOL_CAP_GIB": f"{max(avail - 3, 0.1):.2f}"})
    assert r.returncode == 75  # fits the cap alone but not cap + 6 GiB headroom


def test_starts_vllm_when_memory_is_available(tmp_path) -> None:
    r = run(tmp_path, {**OFFLINE, "CLINIC_POOL_CAP_GIB": "0.01", "CLINIC_HEADROOM_GIB": "0"})
    assert r.returncode == 0, r.stderr
    assert "clinic-preflight: ok" in r.stdout and "VLLM-STARTED serve Qwen/x" in r.stdout


@pytest.mark.parametrize(
    "env",
    [
        {"CLINIC_POOL_CAP_GIB": "0.01"},  # not offline
        {"HF_HUB_OFFLINE": "1", "CLINIC_POOL_CAP_GIB": "0.01"},
        {**OFFLINE, "HF_HUB_OFFLINE": "0", "CLINIC_POOL_CAP_GIB": "0.01"},
    ],
)
def test_refuses_without_offline_mode(tmp_path, env) -> None:
    r = run(tmp_path, env)
    assert r.returncode == 78 and "HF_HUB_OFFLINE" in r.stderr and "VLLM-STARTED" not in r.stdout


def test_refuses_without_a_gpu_memory_cap(tmp_path) -> None:
    r = run(tmp_path, {**OFFLINE, "CLINIC_POOL_CAP_GIB": "0.01"}, ["Qwen/x"])
    assert r.returncode == 78 and "gpu-memory-utilization" in r.stderr


def test_refuses_without_a_pool_cap(tmp_path) -> None:
    r = run(tmp_path, dict(OFFLINE))
    assert r.returncode != 0 and "VLLM-STARTED" not in r.stdout


def test_entrypoint_is_not_world_writable() -> None:
    assert not os.stat(ENTRY).st_mode & 0o002


def test_standalone_refused_without_dedicated_host(tmp_path: Path) -> None:
    """ADR 0017: CLINIC_REQUIRE_DEDICATED=1 refuses unless CLINIC_DEDICATED_HOST=1."""
    base = {**OFFLINE, "CLINIC_POOL_CAP_GIB": "0.01", "CLINIC_HEADROOM_GIB": "0",
            "CLINIC_REQUIRE_DEDICATED": "1"}  # fmt: skip
    refused = run(tmp_path, {**base, "CLINIC_DEDICATED_HOST": "0"})
    assert refused.returncode == 78 and "VLLM-STARTED" not in refused.stdout
    ok = run(tmp_path, {**base, "CLINIC_DEDICATED_HOST": "1"})
    assert ok.returncode == 0 and "VLLM-STARTED" in ok.stdout


def test_speech_server_module_runs_after_the_same_checks(tmp_path) -> None:
    """ADR 0025: CLINIC_SERVER_MODULE execs our server, only after the preflight passed."""
    env = {**OFFLINE, "CLINIC_SERVER_MODULE": "services.speech.asr_server"}
    refused = run(tmp_path, {**env, "CLINIC_POOL_CAP_GIB": "100000"})
    assert refused.returncode == 75
    ok = run(tmp_path, {**env, "CLINIC_POOL_CAP_GIB": "0.01", "CLINIC_HEADROOM_GIB": "0"})
    assert ok.returncode == 0 and "VLLM-STARTED" not in ok.stdout
    bad = run(tmp_path, {**OFFLINE, "CLINIC_SERVER_MODULE": "os", "CLINIC_POOL_CAP_GIB": "0.01",
                         "CLINIC_HEADROOM_GIB": "0"})  # fmt: skip
    assert bad.returncode == 78 and "unknown CLINIC_SERVER_MODULE" in bad.stderr
    no_cap = run(tmp_path, {**env, "CLINIC_POOL_CAP_GIB": "0.01"}, ["--model", "x"])
    assert no_cap.returncode == 78
