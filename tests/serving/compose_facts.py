"""Parsed facts about deploy/compose.yaml for the serving / isolation tests (no Docker needed)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deploy" / "compose.yaml"
MANIFEST = REPO / "deploy" / "models" / "manifest.yaml"


def compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def default(value: str) -> str:
    """'${VAR:-0.05}' -> '0.05'; plain values unchanged."""
    m = re.fullmatch(r"\$\{[A-Z_]+:-([^}]+)\}", str(value))
    return m.group(1) if m else str(value)


def arg(cmd: list, flag: str) -> str | None:
    cmd = [str(c) for c in cmd]
    return default(cmd[cmd.index(flag) + 1]) if flag in cmd else None


def gpu_services(c: dict) -> dict[str, dict]:
    return {
        k: v
        for k, v in c["services"].items()
        if "gpu" in str(v.get("deploy", {})) or "vllm" in str(v.get("image", ""))
    }


def manifest_selected() -> dict[str, str]:
    m = yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))
    entries = m["models"] if isinstance(m, dict) and "models" in m else m
    return {e["repo_id"]: e["revision"] for e in entries if e.get("status") == "selected"}
