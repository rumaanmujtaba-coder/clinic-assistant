# ADR 0001: Target environment and toolchain

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** Rumaan Mujtaba

## Context

The Clinic Assistant runs entirely on premises, on one NVIDIA DGX Spark that **other projects also
use**. Every later choice about models, serving, containers and memory depends on this machine's
facts. This ADR records them as captured in `~/spark_env.txt` on 2026-11-30.

### Hardware and OS

| Item | Value |
|---|---|
| Architecture | `aarch64` |
| OS | Ubuntu 24.04.4 LTS |
| Kernel | 6.17.0-1029-nvidia |
| GPU | NVIDIA GB10 (1 device), persistence mode on |
| Driver | 580.173.02 |
| CUDA | 13.0 (driver), nvcc 13.0.88 |
| Memory | Unified, 121 GiB total as reported by `free` (128 GB nominal) |
| Swap | 15 GiB |
| Disk (`/`) | 3.7 TB NVMe, 2.9 TB free |

`nvidia-smi` reports GPU memory usage as **"Not Supported"** because memory is unified (shared by
CPU and GPU). Use `free -h` for the whole picture and `nvidia-smi --query-compute-apps` for
per-process GPU allocations.

### Load at capture time (shared machine)

| Process | GPU memory |
|---|---|
| VLLM::EngineCore (pid 263479) | 37,248 MiB |
| VLLM::EngineCore (pid 2739075) | 10,041 MiB |
| speech_voice_platform python | 6,743 MiB |
| VLLM::EngineCore (pid 61489) | 5,793 MiB |
| VLLM::EngineCore (pid 55779) | 5,171 MiB |
| python (pid 3367197) | 4,500 MiB |
| python3.12 (pid 2844926) | 335 MiB |
| **Total** | **~68 GiB** |

System memory: 95 GiB used, **26 GiB available**, 22 GiB buff/cache, and **8.4 GiB of swap already
in use**.

### Containers

| Item | Value |
|---|---|
| Docker | 29.2.1, default runtime `runc` |
| GPU access | NVIDIA CDI devices: `nvidia.com/gpu=0`, `nvidia.com/gpu=all`, by UUID |
| vLLM image | `clinic-vllm:0.27.1`, image ID `2c211a1273b4`, retagged from `vllm/vllm-openai:latest`. **vLLM 0.27.1 verified** (see Evidence) |
| Vector DB image | `pgvector/pgvector:pg17` (present locally) |
| Cache/queue image | `redis:7.4-alpine` (present locally) |

### Developer tools

- System Python 3.12.3
- git 2.43.0
- tmux
- Node v24.19.0 / npm (via nvm)
- uv 0.13.10
- The user is in the `docker` group

## Options considered

1. **Develop natively on the Spark** (aarch64 + CUDA 13), with serving in containers.
2. Develop on x86 workstations and cross-build for aarch64.

## Decision

Option 1: all development, testing and serving target the Spark directly. Model serving runs in
the local images listed above. Application services are Python 3.12.

## Toolchain

- **uv** manages Python, virtual environments and dependencies. One tool covers the interpreter,
  venv and lockfile. `uv.lock` gives reproducible installs. It is fast on aarch64, and it supports
  building an offline bundle later (`deploy/`).
- **Offline pre-commit hooks.** Every hook is a `repo: local` hook that runs through
  `uv run --frozen` from the locked dev environment: ruff, pre-commit-hooks checks, a
  secret-filename blocker and detect-secrets. Running hooks never fetches anything from GitHub.
  Hook versions are pinned in `uv.lock` alongside everything else. This matches the
  no-outbound-network principle (CLAUDE.md rule 5) and keeps hooks working on an air-gapped
  machine.
- **Python capped at `>=3.12,<3.13`.** We test on one interpreter only (the system's 3.12.3).
  ML and CUDA wheels for aarch64 often lag behind new Python releases, and an uncapped range lets
  the resolver pick versions we've never run. Raising the cap needs a new ADR.

## Consequences

- Every dependency, wheel and container MUST support **linux/aarch64** and **CUDA 13**. x86-only
  artifacts can't be used.
- **Memory is the scarcest resource.** About 26 GiB was available at capture time, and swap was
  already in use. Our services must fit inside the budget set in ADR 0002, with explicit caps.
- **Pin vLLM by image ID.** Always refer to the vLLM image as `clinic-vllm:0.27.1`
  (ID `2c211a1273b4`), never `vllm/vllm-openai:latest`, which moves over time.
- Other tenants' load changes over time. Re-capture `~/spark_env.txt` before any capacity decision.

## Evidence

- `~/spark_env.txt`, captured 2026-11-30 11:53 (`nvidia-smi`, `free -h`, `df -h`, `docker info`,
  `nvcc --version`, `python3 --version`).
- vLLM version: `vllm.__version__` read inside the image (`vllm/vllm-openai:latest`, ID
  `2c211a1273b4`) returned **0.27.1** before it was retagged as `clinic-vllm:0.27.1`.
  Verified by Rumaan Mujtaba.
- `uv --version` → 0.13.10, `uv python list` → cpython 3.12.3 at `/usr/bin/python3.12`
  (2026-11-30).
