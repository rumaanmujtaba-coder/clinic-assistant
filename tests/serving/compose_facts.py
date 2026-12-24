"""Parsed facts about deploy/compose.yaml for the serving / isolation tests (no Docker needed)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "deploy" / "compose.yaml"
# Gateway routes to the own 4B services (ADR 0015): only with this override (not by default).
COMPOSE_4B = REPO / "deploy" / "compose.standalone-4b.yaml"
GATEWAY_4B_CONF = REPO / "deploy" / "gateway" / "standalone-4b.conf"
MANIFEST = REPO / "deploy" / "models" / "manifest.yaml"
# LAN HTTPS for the gateway (ADR 0039 §4): only with this override (not by default).
COMPOSE_LAN = REPO / "deploy" / "compose.lan.yaml"
GATEWAY_LAN_CONF = REPO / "deploy" / "gateway" / "lan-tls.conf"


def compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def merge(base: dict, over: dict) -> dict:
    """Compose-style merge of an override file: mappings recurse, lists append, scalars replace."""
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        elif isinstance(v, list) and isinstance(out.get(k), list):
            out[k] = [*out[k], *(x for x in v if x not in out[k])]
        else:
            out[k] = v
    return out


def compose_standalone_4b() -> dict:
    """deploy/compose.yaml with the deploy/compose.standalone-4b.yaml override applied."""
    return merge(compose(), yaml.safe_load(COMPOSE_4B.read_text(encoding="utf-8")))


def compose_lan() -> dict:
    """deploy/compose.yaml with the deploy/compose.lan.yaml override applied."""
    return merge(compose(), yaml.safe_load(COMPOSE_LAN.read_text(encoding="utf-8")))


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
