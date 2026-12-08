"""Operator snapshot for the admin dashboard (Phase 13; owner decision 2026-12-07).

    uv run python -m scripts.admin.snapshot [--db NAME] [--out PATH] [--days 14] [--no-host]

The backend's database role may only INSERT into audit_log (H15-C1), so audit-derived figures
are computed here, by an operator, and written as a counts-only JSON file the backend reads:

- audit chain verification (`scripts.audit.verify_chain`): row count, head seq + head hash,
  breaks as seq + kind only;
- per day (clinic-local): guard B decisions (`inbound.checked` by label), escalations raised (by
  source), constrained replies vs patient chat messages;
- host view (unless --no-host): per clinic-* container state/health and memory footprint
  (`scripts.serving.measure`: docker inspect, cgroup files, nvidia-smi; all read-only).

Read-only: the database session is READ ONLY (any write fails), docker is only inspected. No
message text, patient detail or secret is written: only counts, seq numbers, hashes, labels and
container names. Output defaults to deploy/admin/snapshot.json (gitignored); exit 1 if the chain
is broken, 2 if the database could not be read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import psycopg

from scripts.audit.verify_chain import verify
from services.admin.files import SNAPSHOT_SCHEMA, snapshot_path
from services.safety.provenance import CLINIC_TZ

CONTAINERS = [
    "clinic-postgres", "clinic-valkey", "clinic-backend", "clinic-gateway", "clinic-egress",
    "clinic-asr", "clinic-tts", "clinic-llm", "clinic-guard", "clinic-chat", "clinic-embed",
    "clinic-rerank",
]  # fmt: skip

_DAY = "to_char((occurred_at AT TIME ZONE '+05:00')::date, 'YYYY-MM-DD')"


def audit_counts(conn: psycopg.Connection, since: dt.datetime) -> dict[str, Any]:
    q = conn.execute
    inbound: dict[str, dict[str, int]] = {}
    for day, label, n in q(
        f"SELECT {_DAY}, coalesce(details->>'label', 'unknown'), count(*) FROM clinic.audit_log "  # noqa: S608 - constant
        "WHERE action = 'inbound.checked' AND occurred_at >= %s GROUP BY 1, 2",
        (since,),
    ).fetchall():
        inbound.setdefault(day, {})[label] = n
    raised: dict[str, dict[str, int]] = {}
    for day, source, n in q(
        f"SELECT {_DAY}, coalesce(details->>'source', 'unknown'), count(*) FROM clinic.audit_log "  # noqa: S608 - constant
        "WHERE action = 'escalation.raised' AND occurred_at >= %s GROUP BY 1, 2",
        (since,),
    ).fetchall():
        raised.setdefault(day, {})[source] = n
    constrained = q(
        "SELECT count(*) FROM clinic.audit_log WHERE action = 'chat.constrained_reply' "
        "AND occurred_at >= %s",
        (since,),
    ).fetchone()[0]
    patient_msgs = q(
        "SELECT count(*) FROM clinic.chat_messages WHERE role = 'patient' AND created_at >= %s",
        (since,),
    ).fetchone()[0]
    return {
        "since": since.isoformat(),
        "inbound_checked_by_day": [{"day": d, **inbound[d]} for d in sorted(inbound)],
        "escalations_raised_by_day": [{"day": d, **raised[d]} for d in sorted(raised)],
        "constrained_replies": {
            "constrained": constrained,
            "patient_messages": patient_msgs,
            "share": round(constrained / patient_msgs, 4) if patient_msgs else None,
        },
    }


def chain(conn: psycopg.Connection) -> dict[str, Any]:
    count, breaks = verify(conn)
    head = conn.execute(
        "SELECT seq, hash FROM clinic.audit_log ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    return {
        "intact": not breaks,
        "rows": count,
        "head_seq": head[0] if head else None,
        "head_hash": head[1] if head else None,
        "breaks": [{"seq": b.seq, "kind": b.kind} for b in breaks[:50]],
        "break_count": len(breaks),
        "note": "tail truncation is not detectable from the table alone (RR-01)",
    }


def host_view() -> dict[str, Any]:
    out: dict[str, Any] = {"containers": {}, "memory": None}
    for name in CONTAINERS:
        r = subprocess.run(  # noqa: S603
            [  # noqa: S607 - operator tool, docker on PATH (as scripts.serving.measure)
                "docker",
                "inspect",
                "-f",
                "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}",
                name,
            ],  # noqa: S607, E501
            capture_output=True,
            text=True,
            check=False,
        )
        parts = r.stdout.split()
        out["containers"][name] = (
            {"state": parts[0], "health": parts[1] if len(parts) > 1 else None}
            if r.returncode == 0 and parts
            else {"state": "absent", "health": None}
        )
    try:
        from scripts.serving.measure import snapshot as measure

        present = [n for n, c in out["containers"].items() if c["state"] == "running"]
        m = measure(present)
        out["memory"] = {
            "mem_available_gib": m["mem_available_gib"],
            "swap_used_gib": m["swap_used_gib"],
            "containers": {
                n: ({"footprint_gib": c["footprint_gib"], "gpu_mib": c["gpu_mib"]} if c else None)
                for n, c in m["containers"].items()
            },
        }
    except Exception as exc:  # noqa: BLE001 - reported, never hidden
        out["memory"] = {"error": type(exc).__name__}
    return out


def build(conn: psycopg.Connection, now: dt.datetime, days: int, host: bool) -> dict[str, Any]:
    since = dt.datetime.combine(
        now.astimezone(CLINIC_TZ).date() - dt.timedelta(days=days - 1), dt.time(0), CLINIC_TZ
    )
    snap: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "generated_at": now.isoformat(),
        "audit_chain": chain(conn),
        "audit": audit_counts(conn, since),
    }
    if host:
        snap.update(host_view())
    return snap


def write_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    from services.api.settings import get_settings

    ap = argparse.ArgumentParser(description="Admin dashboard operator snapshot (read-only).")
    ap.add_argument("--db", help="database name (default: CLINIC_DB_NAME)")
    ap.add_argument("--out", type=Path, help="output path (default: deploy/admin/snapshot.json)")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--no-host", action="store_true", help="skip docker / memory inspection")
    args = ap.parse_args(argv)
    try:
        with psycopg.connect(**get_settings().conn_kwargs("superuser", args.db)) as conn:
            conn.read_only = True  # every statement in this session is read-only
            snap = build(conn, dt.datetime.now(dt.UTC), args.days, not args.no_host)
    except psycopg.Error as exc:
        print(f"snapshot: cannot read the database ({type(exc).__name__})", file=sys.stderr)
        return 2
    out = args.out or snapshot_path()
    write_atomic(out, snap)
    c = snap["audit_chain"]
    print(f"snapshot written: {out} (audit chain {'intact' if c['intact'] else 'BROKEN'}, "
          f"{c['rows']} rows)")  # fmt: skip
    return 0 if c["intact"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
