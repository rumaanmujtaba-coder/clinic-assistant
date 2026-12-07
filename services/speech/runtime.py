"""Shared start-up rules for the speech model services (clinic-asr, clinic-tts; ADR 0025).

Started by deploy/vllm/entrypoint.sh (CLINIC_SERVER_MODULE), after its preflight: MemAvailable
>= pool cap + 6 GiB (H14-C2), offline (H11-C2), an explicit --gpu-memory-utilization (H14-C1).
Here, the same flags are enforced in-process:
- `--gpu-memory-utilization F` -> torch.cuda.set_per_process_memory_fraction(F): the PyTorch
  allocator cannot take more than F x total device memory (same meaning as vLLM's flag);
- `--max-num-seqs N` -> at most N concurrent requests/streams; more are refused (503/1013);
- `--max-model-len L` -> bounded output (ASR decoder tokens; TTS characters per request);
- models load from the read-only HF cache at the manifest revision only (local_files_only).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

READY = Path("/tmp/clinic-ready")  # noqa: S108 - container-local marker the healthcheck reads


def base_parser(description: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container port, internal network
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--gpu-memory-utilization", type=float, required=True)
    p.add_argument("--max-model-len", type=int, required=True)
    p.add_argument("--max-num-seqs", type=int, required=True)
    return p


def require_offline() -> None:
    for var in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
        if os.environ.get(var) != "1":
            raise SystemExit(f"REFUSED: {var}=1 is required (ADR 0003)")


def apply_gpu_cap(fraction: float) -> None:
    import torch  # noqa: PLC0415

    if not 0 < fraction <= 0.12:  # the shared-profile ceiling per service (H14-C1)
        raise SystemExit(f"REFUSED: --gpu-memory-utilization {fraction} outside (0, 0.12]")
    torch.cuda.set_per_process_memory_fraction(fraction)


def pinned_dir(repo_id: str, revision: str) -> str:
    """The local snapshot of exactly this revision; never a download."""
    from huggingface_hub import snapshot_download  # noqa: PLC0415

    return snapshot_download(repo_id, revision=revision, local_files_only=True)


def mark_ready() -> None:
    READY.write_text("ready\n", encoding="utf-8")


def gpu_stats() -> dict:
    import torch  # noqa: PLC0415

    return {
        "allocated_gib": round(torch.cuda.memory_allocated() / 2**30, 3),
        "reserved_gib": round(torch.cuda.memory_reserved() / 2**30, 3),
        "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 3),
    }
