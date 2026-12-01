"""Dataset tooling CLI (ADR 0012). Offline; reads and writes only under datasets/.

uv run python -m datasets.tools check [NAME ...]        # all rules + leakage; exit 1 on failure
uv run python -m datasets.tools ingest NAME FILE.jsonl ...   # add authored items (family splits)
uv run python -m datasets.tools freeze NAME             # record the test checksum (once, ever)
uv run python -m datasets.tools stats NAME
uv run python -m datasets.tools resplit NAME FILE.jsonl ... --reason TEXT --adr "ADR NNNN"
    # re-assign every family and re-freeze; only before any system was evaluated on test
uv run python -m datasets.tools review-export NAME --split test [--red-flags-only]
uv run python -m datasets.tools review-apply datasets/review/SHEET.csv [--role clinician]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from datasets.tools import review
from datasets.tools.core import SPLITS, Dataset, DatasetError, discover, find_leaks, read_jsonl


def check(names: list[str]) -> int:
    names = names or discover()
    failed = False
    loaded = []
    for name in names:
        try:
            ds = Dataset.load(name)
        except DatasetError as exc:
            print(f"FAIL {name}: {exc}")
            failed = True
            continue
        loaded.append(ds)
        problems = ds.problems()
        if problems:
            failed = True
            print(f"FAIL {name}: {len(problems)} problem(s)")
            for p in problems:
                print(f"  - {p}")
        else:
            n = {s: len(ds.items[s]) for s in SPLITS}
            print(f"ok   {name}: {n}, frozen test: {bool(ds.frozen)}")
    leaks = find_leaks(loaded)
    if leaks:
        failed = True
        print(f"\n!!! LEAKAGE CHECK FAILED: {len(leaks)} leak(s) across splits !!!")
        for leak in leaks:
            print(f"  {leak}")
    else:
        print(f"leakage check: PASS (0 leaks across {len(loaded)} dataset(s))")
    return 1 if failed else 0


def stats(name: str) -> int:
    ds = Dataset.load(name)
    for split in SPLITS:
        items = ds.items[split]
        print(f"{split}: {len(items)} items, {len({i['family'] for i in items})} families")
        for key in ("language", "channel", "urgency", "red_flag", "category", "expected_behaviour"):
            if items and key in items[0]:
                print(f"  {key}: {dict(sorted(Counter(str(i[key]) for i in items).items()))}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="datasets.tools", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("names", nargs="*")
    i = sub.add_parser("ingest")
    i.add_argument("name")
    i.add_argument("files", nargs="+", type=Path)
    f = sub.add_parser("freeze")
    f.add_argument("name")
    s = sub.add_parser("stats")
    s.add_argument("name")
    r = sub.add_parser("resplit")
    r.add_argument("name")
    r.add_argument("files", nargs="*", type=Path)
    r.add_argument("--reason", required=True)
    r.add_argument("--adr", required=True)
    re_ = sub.add_parser("review-export")
    re_.add_argument("name")
    re_.add_argument("--split", choices=SPLITS, default="test")
    re_.add_argument("--red-flags-only", action="store_true")
    ra = sub.add_parser("review-apply")
    ra.add_argument("sheet", type=Path)
    ra.add_argument("--role", choices=("stand-in", "clinician"), default="stand-in")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "check":
            return check(args.names)
        if args.cmd == "stats":
            return stats(args.name)
        if args.cmd == "review-export":
            path = review.export(args.name, args.split, args.red_flags_only)
            print(f"wrote {path} and {path.with_suffix('.md')}")
            return 0
        if args.cmd == "review-apply":
            print(f"applied review decisions: {review.apply(args.sheet, role=args.role)}")
            return 0
        ds = Dataset.load(args.name)
        if args.cmd == "ingest":
            items = [it for path in args.files for it in read_jsonl(path)]
            added = ds.ingest(items)
            print(f"ingested {sum(added.values())} items into {args.name}: {added}")
            return 0
        if args.cmd == "resplit":
            items = [it for path in args.files for it in read_jsonl(path)]
            digest = ds.resplit(items, args.reason, args.adr)
            print(f"re-split {args.name} and re-froze the test split: sha256 {digest}")
            return 0
        if args.cmd == "freeze":
            print(f"froze {args.name} test split: sha256 {ds.freeze()}")
            return 0
    except DatasetError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
