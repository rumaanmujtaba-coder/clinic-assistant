"""Generate (and optionally load) the synthetic population.

    uv run python -m datasets.synthetic.generator --size small            # files only
    uv run python -m datasets.synthetic.generator --size small --load --db clinic
    uv run python -m datasets.synthetic.generator --size full --load --db clinic_scale \\
        --fresh-db --record eval/results/scale

--fresh-db drops and recreates the target database and migrates it to head (operator use).
"""

from __future__ import annotations

import argparse
import json
import resource
import time
from datetime import date
from pathlib import Path

from datasets.synthetic.generator.core import DEFAULT_AS_OF, DEFAULT_SEED, REPO, SIZES, Generator


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Synthetic population generator (ADR 0011).")
    ap.add_argument("--size", choices=sorted(SIZES), default="small")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--as-of", type=date.fromisoformat, default=DEFAULT_AS_OF)
    ap.add_argument("--out", type=Path, help="default: datasets/synthetic/out/<size>-<seed>")
    ap.add_argument("--load", action="store_true")
    ap.add_argument("--db", help="target database (default: CLINIC_DB_NAME)")
    ap.add_argument("--fresh-db", action="store_true")
    ap.add_argument("--record", type=Path, help="write load timings/size JSON to this directory")
    args = ap.parse_args(argv)
    out = args.out or REPO / "datasets" / "synthetic" / "out" / f"{args.size}-{args.seed}"

    t = time.perf_counter()
    manifest = Generator(args.size, args.seed, args.as_of).run(out)
    gen_s = time.perf_counter() - t
    print(f"generated {args.size} (seed {args.seed}) in {gen_s:.1f} s -> {out}")
    for k, v in manifest["counts"].items():
        print(f"  {k:24s} {v:>10,}")
    if not args.load:
        return 0

    import psycopg
    from psycopg import sql

    from datasets.synthetic.generator.load import load
    from scripts.db.bootstrap import apply_seed_profile, ensure_database, ensure_roles, migrate
    from services.api.settings import get_settings

    settings = get_settings()
    db = args.db or settings.clinic_db_name
    if args.fresh_db:
        with psycopg.connect(**settings.conn_kwargs("superuser", "postgres"), autocommit=True) as c:
            c.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (db,)
            )
            c.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db)))
        ensure_roles(settings)
        ensure_database(settings, db)
        migrate(settings, db)
    # Loading needs the seed-only transition path; refused when the profile is production.
    apply_seed_profile(settings, db)
    with psycopg.connect(**settings.conn_kwargs("superuser", db)) as conn:
        timings = load(conn, out)
        size_bytes = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
    rss_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    print(
        f"loaded into {db} in {timings['total']:.1f} s; database size "
        f"{size_bytes / 2**20:,.0f} MiB; loader peak RSS {rss_mib:,.0f} MiB"
    )
    if args.record:
        args.record.mkdir(parents=True, exist_ok=True)
        rec = {
            "size": args.size,
            "seed": args.seed,
            "as_of": args.as_of.isoformat(),
            "db": db,
            "generate_seconds": round(gen_s, 1),
            "load_seconds": {k: round(v, 2) for k, v in timings.items()},
            "database_size_bytes": size_bytes,
            "loader_peak_rss_mib": round(rss_mib),
            "counts": manifest["counts"],
        }
        path = args.record / f"load_{args.size}.json"
        path.write_text(json.dumps(rec, indent=2) + "\n")
        print(f"recorded {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
