"""Scale check: p50/p95 latency of the main access paths (Phase 2, ADR 0011).

    uv run python -m eval.scale.run_scale_check --db clinic_scale [--runs 1000]

Runs every query as the backend role (clinic_app) with server-side prepared statements, over
`runs` distinct, deterministically sampled parameters, after a short warm-up. Timing is
client-side wall time per execute + fetchall over the local loopback (what the backend sees).
Writes timings.json, summary.md and explain_<query>.txt (EXPLAIN ANALYZE BUFFERS) to --out.
Target: p95 < 50 ms per query. Synthetic data only.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from datetime import date, timedelta
from pathlib import Path

import psycopg

from services.api.settings import REPO, get_settings

TARGET_P95_MS = 50.0
AS_OF = date(2026, 12, 1)

QUERIES: dict[str, str] = {
    "patient_by_mrn": """
        SELECT id, mrn, given_name, family_name, date_of_birth, phone
          FROM patients WHERE mrn = %(mrn)s""",
    "patient_by_phone": """
        SELECT id, mrn, given_name, family_name, date_of_birth
          FROM patients WHERE phone = %(phone)s""",
    "encounter_history": """
        SELECT e.id, e.started_at, e.encounter_type, e.complaint_code, e.chief_complaint,
               pr.display_name, nv.state AS note_state, nv.approved_at
          FROM encounters e
          JOIN providers pr ON pr.id = e.provider_id
          LEFT JOIN notes n ON n.encounter_id = e.id
          LEFT JOIN note_versions nv ON nv.note_id = n.id AND nv.state IN ('approved', 'draft')
         WHERE e.patient_id = %(patient_id)s
         ORDER BY e.started_at DESC
         LIMIT 50""",
    "provider_day_schedule": """
        SELECT s.starts_at, s.status, a.id AS appointment_id, a.status AS appointment_status,
               pt.mrn, pt.given_name, pt.family_name
          FROM slots s
          LEFT JOIN appointments a ON a.slot_id = s.id AND a.status <> 'cancelled'
          LEFT JOIN patients pt ON pt.id = a.patient_id
         WHERE s.provider_id = %(provider_id)s
           AND s.starts_at >= %(day)s::date::timestamp AT TIME ZONE 'Asia/Karachi'
           AND s.starts_at < (%(day)s::date + 1)::timestamp AT TIME ZONE 'Asia/Karachi'
         ORDER BY s.starts_at""",
    "lab_trend": """
        SELECT observed_at, value_numeric, unit, ref_low, ref_high, abnormal_flag, state
          FROM results
         WHERE patient_id = %(patient_id)s AND code = %(code)s
         ORDER BY observed_at""",
    "overdue_follow_ups": """
        SELECT f.id, f.due_date, f.kind, f.state, pt.mrn, pt.given_name, pt.family_name,
               (f.due_date < %(today)s::date) AS overdue
          FROM follow_ups f
          JOIN patients pt ON pt.id = f.patient_id
         WHERE f.state IN ('approved', 'scheduled') AND f.due_date < %(today)s::date + 7
         ORDER BY f.due_date
         LIMIT 100""",
}


def sample_params(conn: psycopg.Connection, runs: int) -> dict[str, list[dict]]:
    """Deterministic parameter samples (setseed + ORDER BY random())."""
    conn.execute("SELECT setseed(0.20261201)")

    def col(sql: str) -> list:
        return [r[0] if len(r) == 1 else r for r in conn.execute(sql).fetchall()]

    mrns = col(f"SELECT mrn FROM patients ORDER BY random() LIMIT {runs}")  # noqa: S608
    phones = col(f"SELECT phone FROM patients ORDER BY random() LIMIT {runs}")  # noqa: S608
    patients = col(
        f"SELECT patient_id FROM encounters GROUP BY patient_id "  # noqa: S608
        f"ORDER BY random() LIMIT {runs}"
    )
    providers = col("SELECT id FROM providers ORDER BY id")
    trend = col(
        "SELECT patient_id, code FROM results WHERE code IN ('hba1c', 'creat', 'hb', 'tsh') "  # noqa: S608
        f"GROUP BY 1, 2 HAVING count(*) >= 2 ORDER BY random() LIMIT {runs}"
    )
    days = [AS_OF - timedelta(days=28) + timedelta(days=i % 56) for i in range(runs)]
    return {
        "patient_by_mrn": [{"mrn": m} for m in mrns],
        "patient_by_phone": [{"phone": p} for p in phones],
        "encounter_history": [{"patient_id": p} for p in patients],
        "provider_day_schedule": [
            {"provider_id": providers[(i * 7) % len(providers)], "day": days[i]}
            for i in range(runs)
        ],
        "lab_trend": [{"patient_id": p, "code": c} for p, c in trend],
        "overdue_follow_ups": [
            {"today": AS_OF - timedelta(days=14) + timedelta(days=i % 28)} for i in range(runs)
        ],
    }


def pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(q * (len(ordered) - 1))))
    return ordered[k]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="p50/p95 scale check of the main access paths")
    ap.add_argument("--db", default="clinic_scale")
    ap.add_argument("--runs", type=int, default=1000)
    ap.add_argument("--warmup", type=int, default=50)
    ap.add_argument("--out", type=Path, default=REPO / "eval" / "results" / "scale")
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    settings = get_settings()

    with psycopg.connect(
        **settings.conn_kwargs("superuser", args.db), options="-c search_path=clinic"
    ) as su:
        params = sample_params(su, args.runs)
        counts = {
            t: su.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608
            for t in (
                "patients",
                "encounters",
                "slots",
                "appointments",
                "results",
                "follow_ups",
                "note_versions",
                "audit_log",
            )
        }
        pg_version = su.execute("SHOW server_version").fetchone()[0]
        db_size = su.execute("SELECT pg_database_size(current_database())").fetchone()[0]

    results: dict[str, dict] = {}
    with psycopg.connect(
        **settings.conn_kwargs("app", args.db), autocommit=True, options="-c search_path=clinic"
    ) as app:
        for name, sql in QUERIES.items():
            plist = params[name]
            for p in plist[: args.warmup]:
                app.execute(sql, p, prepare=True).fetchall()
            times_ms: list[float] = []
            rows: list[int] = []
            for p in plist:
                t = time.perf_counter()
                fetched = app.execute(sql, p, prepare=True).fetchall()
                times_ms.append((time.perf_counter() - t) * 1000)
                rows.append(len(fetched))
            p95 = pct(times_ms, 0.95)
            results[name] = {
                "runs": len(times_ms),
                "p50_ms": round(statistics.median(times_ms), 3),
                "p95_ms": round(p95, 3),
                "p99_ms": round(pct(times_ms, 0.99), 3),
                "max_ms": round(max(times_ms), 3),
                "mean_rows": round(statistics.mean(rows), 1),
                "target_p95_ms": TARGET_P95_MS,
                "pass": p95 < TARGET_P95_MS,
            }
            plan = app.execute("EXPLAIN (ANALYZE, BUFFERS, SETTINGS) " + sql, plist[0]).fetchall()
            (args.out / f"explain_{name}.txt").write_text(
                f"-- {name} (params: sample #0; synthetic data)\n{sql.strip()}\n\n"
                + "\n".join(r[0] for r in plan)
                + "\n"
            )

    record = {
        "date": date.today().isoformat(),
        "database": args.db,
        "postgres": pg_version,
        "host": platform.machine(),
        "database_size_bytes": db_size,
        "row_counts": counts,
        "method": f"{args.runs} distinct params per query after {args.warmup} warm-up runs; "
        "clinic_app role; prepared statements; client wall time over loopback",
        "results": results,
    }
    (args.out / "timings.json").write_text(json.dumps(record, indent=2, default=str) + "\n")
    lines = [
        "# Scale check results",
        "",
        f"- Database `{args.db}` (PostgreSQL {pg_version}, {platform.machine()}), "
        f"{db_size / 2**30:.2f} GiB on disk. Synthetic data only.",
        f"- Rows: {', '.join(f'{k} {v:,}' for k, v in counts.items())}.",
        f"- Method: {record['method']}.",
        "",
        "| Query | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | rows (mean) | p95 < 50 ms |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, r in results.items():
        lines.append(
            f"| {name} | {r['p50_ms']} | {r['p95_ms']} | {r['p99_ms']} | {r['max_ms']} "
            f"| {r['mean_rows']} | {'yes' if r['pass'] else '**NO**'} |"
        )
    (args.out / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if all(r["pass"] for r in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
