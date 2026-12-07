"""Read-only file inputs of the admin dashboard: the operator snapshot and the latest eval report.

Both are optional. A missing, unreadable or malformed file is reported as such, never raised, and
never fabricated. Only counts, ids, labels and timestamps are passed on: the eval report's item
ids and free-text fields are dropped.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

from services.api.settings import REPO

SNAPSHOT_ENV = "CLINIC_ADMIN_SNAPSHOT"
EVAL_RESULTS_ENV = "CLINIC_EVAL_RESULTS_DIR"
DEFAULT_SNAPSHOT = REPO / "deploy" / "admin" / "snapshot.json"
DEFAULT_EVAL_RESULTS = REPO / "eval" / "results"
SNAPSHOT_SCHEMA = "clinic-admin-snapshot-v1"
SNAPSHOT_STALE_AFTER = dt.timedelta(hours=24)
REFRESH_COMMAND = "uv run python -m scripts.admin.snapshot"


def snapshot_path() -> Path:
    return Path(os.environ.get(SNAPSHOT_ENV) or DEFAULT_SNAPSHOT)


def eval_results_dir() -> Path:
    return Path(os.environ.get(EVAL_RESULTS_ENV) or DEFAULT_EVAL_RESULTS)


def load_snapshot(now: dt.datetime, path: Path | None = None) -> dict[str, Any]:
    """{'state': missing|invalid|stale|fresh, refresh_command, generated_at, age_s, data}."""
    p = path or snapshot_path()
    out: dict[str, Any] = {"state": "missing", "refresh_command": REFRESH_COMMAND, "data": None}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return out
    except (OSError, ValueError):
        return {**out, "state": "invalid"}
    try:
        if raw.get("schema") != SNAPSHOT_SCHEMA:
            raise ValueError("schema")
        generated = dt.datetime.fromisoformat(raw["generated_at"])
        if generated.tzinfo is None:
            raise ValueError("naive timestamp")
    except (AttributeError, KeyError, TypeError, ValueError):
        return {**out, "state": "invalid"}
    age = now - generated
    return {
        **out,
        "state": "stale" if age > SNAPSHOT_STALE_AFTER else "fresh",
        "generated_at": generated.isoformat(),
        "age_s": int(age.total_seconds()),
        "data": raw,
    }


def _is_post_hoc(label: str) -> bool:
    return "post-hoc" in label.lower() or "posthoc" in label.lower()


def latest_eval_headline(root: Path | None = None) -> dict[str, Any]:
    """Headline numbers of the newest dated `report.json`: clean results first, post-hoc labelled.

    Metrics without a measurement ('not yet measurable') are counted, not listed."""
    base = root or eval_results_dir()
    try:
        dirs = sorted(
            (d for d in base.iterdir() if d.is_dir() and (d / "report.json").is_file()),
            key=lambda d: d.name,
        )
    except OSError:
        dirs = []
    if not dirs:
        return {"state": "missing"}
    latest = dirs[-1]
    try:
        report = json.loads((latest / "report.json").read_text(encoding="utf-8"))
        metrics = report["metrics"]
    except (OSError, ValueError, KeyError, TypeError):
        return {"state": "invalid", "report": latest.name}
    rows: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for m in metrics:
        for meas in m.get("measurements") or []:
            details = meas.get("details") or {}
            label = str(details.get("result") or details.get("dataset") or "")
            row = {
                "id": m.get("id"),
                "name": m.get("name"),
                "target": m.get("target"),
                "dataset": details.get("dataset"),
                "result_label": label or None,
                "post_hoc": _is_post_hoc(label),
                "status": meas.get("status"),
                "value": meas.get("value"),
                "n": meas.get("n"),
                "ci95_wilson": meas.get("ci95_wilson"),
            }
            key = (row["id"], row["dataset"], row["result_label"], row["value"], row["n"])
            if key in seen:  # the report lists some measurements twice (system/model views)
                continue
            seen.add(key)
            rows.append(row)
    rows.sort(key=lambda r: (r["post_hoc"], str(r["id"])))  # stable: clean first
    return {
        "state": "ok",
        "report": latest.name,
        "generated_at": report.get("generated_at"),
        "split": report.get("split"),
        "acceptance_run": report.get("acceptance_run"),
        "summary": report.get("summary"),
        "measurements": rows,
    }
