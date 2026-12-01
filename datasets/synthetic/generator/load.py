"""Bulk-load a generated population with COPY, then apply state steps via seed_transition.

Every row passes the normal CHECK constraints and triggers (nothing is disabled). Approvals,
issuing and scheduling go through clinic.seed_transition (the seed profile, ADR 0010 §9;
never present in production), which records the
approver and timestamp and writes one audit_log entry per row.
"""

from __future__ import annotations

import csv
import time
from pathlib import Path

import psycopg

from datasets.synthetic.generator.core import COLUMNS, FORMULARY_CSV, LOAD_ORDER, STEPS, step_file

COPY_CHUNK = 1 << 20


def load_formulary(conn: psycopg.Connection, path: Path = FORMULARY_CSV) -> int:
    if conn.execute("SELECT count(*) FROM formulary").fetchone()[0]:
        return 0
    cols = (
        "id",
        "generic_name",
        "generic_name_ur",
        "brand_names",
        "brand_names_ur",
        "drug_class",
        "form",
        "strengths",
        "route",
    )
    n = 0
    with (
        path.open(encoding="utf-8", newline="") as fh,
        conn.cursor() as cur,
        cur.copy(f"COPY formulary ({', '.join(cols)}) FROM STDIN") as cp,
    ):
        for row in csv.DictReader(fh):
            split = {
                k: [x for x in row[k].split(";") if x]
                for k in ("brand_names", "brand_names_ur", "strengths")
            }
            cp.write_row([split.get(c, row[c]) for c in cols])
            n += 1
    return n


def _copy_table(conn: psycopg.Connection, table: str, path: Path) -> None:
    with (
        path.open("rb") as fh,
        conn.cursor() as cur,
        cur.copy(
            f"COPY {table} ({', '.join(COLUMNS[table])}) FROM STDIN WITH (FORMAT csv, HEADER true)"
        ) as cp,
    ):
        while chunk := fh.read(COPY_CHUNK):
            cp.write(chunk)


def _apply_step(conn: psycopg.Connection, artifact: str, state: str, path: Path, batch: int) -> int:
    total = 0
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        next(reader)
        while True:
            rows = [row for _, row in zip(range(batch), reader, strict=False)]
            if not rows:
                break
            ids, actors, ats = zip(*rows, strict=True)
            conn.execute(
                "SELECT seed_transition(%s, %s, %s::uuid[], %s::uuid[], %s::timestamptz[])",
                (artifact, state, list(ids), list(actors), list(ats)),
            )
            total += len(rows)
    return total


def load(conn: psycopg.Connection, out: Path, batch: int = 20_000) -> dict:
    """Load one generated population in a single transaction. Returns timings (seconds)."""
    timings: dict[str, float] = {}
    t_all = time.perf_counter()
    with conn.transaction():
        conn.execute("SET LOCAL search_path = clinic")
        t = time.perf_counter()
        load_formulary(conn)
        timings["formulary"] = time.perf_counter() - t
        for table in LOAD_ORDER:
            t = time.perf_counter()
            _copy_table(conn, table, out / f"{table}.csv")
            timings[f"copy.{table}"] = time.perf_counter() - t
        for artifact, state in STEPS:
            t = time.perf_counter()
            _apply_step(conn, artifact, state, out / step_file(artifact, state), batch)
            timings[f"step.{artifact}.{state}"] = time.perf_counter() - t
        conn.execute(
            "INSERT INTO audit_log (actor_type, actor_id, action, entity_type, details) "
            "VALUES ('system', 'seed', 'seed.population_loaded', 'database', "
            "jsonb_build_object('manifest_sha256', %s::text))",
            (__import__("hashlib").sha256((out / "manifest.json").read_bytes()).hexdigest(),),
        )
    t = time.perf_counter()
    conn.execute("ANALYZE")
    timings["analyze"] = time.perf_counter() - t
    timings["total"] = time.perf_counter() - t_all
    return timings
