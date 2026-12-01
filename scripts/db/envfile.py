"""Read and update the gitignored deploy/.env without ever printing secret values."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ENV_PATH = REPO / "deploy" / ".env"
EXAMPLE_PATH = REPO / "deploy" / ".env.example"
PLACEHOLDER = "CHANGE_ME"


def read_env(path: Path = ENV_PATH) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def set_values(updates: dict[str, str], path: Path = ENV_PATH) -> None:
    """Set keys in place (replacing an existing or commented-out line), keep everything else."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    pending = dict(updates)
    out: list[str] = []
    for raw in lines:
        stripped = raw.strip().lstrip("#").strip()
        key = stripped.partition("=")[0].strip() if "=" in stripped else None
        if key in pending:
            out.append(f"{key}={pending.pop(key)}")
        else:
            out.append(raw)
    out.extend(f"{k}={v}" for k, v in pending.items())
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def generate_secret() -> str:
    # URL-safe alphabet only: no quoting issues in .env, compose interpolation or DSNs.
    return secrets.token_urlsafe(32)
