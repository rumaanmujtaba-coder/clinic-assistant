"""Verify the audit_log hash chain (CLAUDE.md rule 4, hazard H15).

    uv run python -m scripts.audit.verify_chain [--db NAME]

Recomputes every row's hash in Python, independently of the database's own trigger, and checks:
  * seq runs 1..N with no gaps (a deleted row shows up as a gap),
  * each prev_hash equals the previous row's hash (the genesis prev_hash is 64 zeros),
  * each hash equals sha256(prev_hash || canonical(row)).
Exit code 0 = intact, 1 = broken, 2 = could not run. Output holds seq numbers only, never content.

Limit: deleting the newest rows (a truncated tail) is undetectable from the table alone; Phase 13
anchors the head hash outside the database (H15-C2 verifier job).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import psycopg

GENESIS = "0" * 64

# Column order and text forms MUST match clinic.audit_canonical() in migration 0001.
CANONICAL_SELECT = """
SELECT seq,
       seq::text AS seq_text,
       to_char(occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
       actor_type, actor_id, action, entity_type, entity_id, patient_id::text,
       model_id, prompt_version, source_links::text, details::text,
       prev_hash, hash
  FROM clinic.audit_log
 ORDER BY seq
"""


def field(value: str | None) -> str:
    return "~;" if value is None else f"{len(value)}:{value};"


def row_hash(prev_hash: str, canonical_fields: Sequence[str | None]) -> str:
    canonical = "".join(field(v) for v in canonical_fields)
    return hashlib.sha256((prev_hash + canonical).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Break:
    seq: int
    kind: str  # gap | prev_hash | hash


def verify_rows(rows: Iterable[Sequence]) -> tuple[int, list[Break]]:
    breaks: list[Break] = []
    expected_seq = 1
    prev = GENESIS
    count = 0
    for row in rows:
        seq, canonical, prev_hash, stored_hash = row[0], row[1:13], row[13], row[14]
        count += 1
        if seq != expected_seq:
            breaks.append(Break(seq, "gap"))
        if prev_hash != prev:
            breaks.append(Break(seq, "prev_hash"))
        if row_hash(prev_hash, canonical) != stored_hash:
            breaks.append(Break(seq, "hash"))
        prev = stored_hash
        expected_seq = seq + 1
    return count, breaks


def verify(conn: psycopg.Connection) -> tuple[int, list[Break]]:
    with conn.cursor() as cur:
        cur.execute(CANONICAL_SELECT)
        return verify_rows(cur)


def main(argv: list[str] | None = None) -> int:
    from services.api.settings import get_settings

    parser = argparse.ArgumentParser(description="Verify the audit_log hash chain.")
    parser.add_argument("--db", help="database name (default: CLINIC_DB_NAME)")
    args = parser.parse_args(argv)
    try:
        with psycopg.connect(**get_settings().conn_kwargs("superuser", args.db)) as conn:
            count, breaks = verify(conn)
    except psycopg.Error as exc:
        print(f"verify_chain: cannot read audit_log ({type(exc).__name__})", file=sys.stderr)
        return 2
    if breaks:
        for b in breaks:
            print(f"BREAK seq={b.seq} kind={b.kind}")
        print(f"audit chain BROKEN: {len(breaks)} break(s) in {count} row(s)")
        return 1
    print(f"audit chain intact: {count} row(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
