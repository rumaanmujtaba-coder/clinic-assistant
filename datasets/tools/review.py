"""Stand-in review sheets (ADR 0005, ADR 0012 §8).

    uv run python -m datasets.tools review-export triage --split test --red-flags-only
        -> datasets/review/triage_test_redflags.csv and .md
    uv run python -m datasets.tools review-apply datasets/review/triage_test_redflags.csv
        -> writes completed rows into datasets/triage/manifest.json

The sheet carries each item's sha256: a decision applies only to the exact version reviewed.
Applying a review changes only the manifest's review fields, never an item, so frozen test
splits stay byte-identical. Reviewer role defaults to `stand-in` (ADR 0005); `clinician` must be
passed explicitly.
"""

from __future__ import annotations

import csv
import re
from datetime import date
from pathlib import Path

from datasets.tools.core import DATASETS_DIR, Dataset, DatasetError

REVIEW_DIR = DATASETS_DIR / "review"
LABEL_COLUMNS = ("id", "sha256", "text", "label", "urgency", "category", "citation")
REVIEW_COLUMNS = ("decision", "comment", "reviewer", "date")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _citation(item: dict) -> str:
    cit = item["citation"]
    head = cit["guideline"] or "CITATION TO VERIFY"
    return f"{head} — {cit['criterion']}"


def triage_rows(ds: Dataset, split: str, red_flags_only: bool) -> list[dict]:
    sha = {r["id"]: r["sha256"] for r in ds.manifest["items"]}
    rows = []
    for item in sorted(ds.items[split], key=lambda i: i["id"]):
        if red_flags_only and not item["red_flag"]:
            continue
        rows.append(
            {
                "id": item["id"],
                "sha256": sha[item["id"]],
                "text": item["text"],
                "label": "red flag" if item["red_flag"] else "no red flag",
                "urgency": item["urgency"],
                "category": item["red_flag_category"] or "",
                "citation": _citation(item),
                **dict.fromkeys(REVIEW_COLUMNS, ""),
            }
        )
    return rows


def export(
    name: str,
    split: str,
    red_flags_only: bool,
    out_dir: Path = REVIEW_DIR,
    base: Path = DATASETS_DIR,
) -> Path:
    ds = Dataset.load(name, base)
    if ds.card["schema"] != "triage":
        raise DatasetError("review sheets are implemented for the triage schema only")
    rows = triage_rows(ds, split, red_flags_only)
    stem = f"{name}_{split}" + ("_redflags" if red_flags_only else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / f"{stem}.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=LABEL_COLUMNS + REVIEW_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    md = [
        f"# Review sheet: {name} / {split}" + (" / red flags" if red_flags_only else ""),
        "",
        f"{len(rows)} items. Fill in **{csv_path.name}** (this page is a read-only view).",
        "",
        "- `decision`: `accept` (label, urgency, category and citation are right) or `flag`",
        "  (something is wrong: say what in `comment`).",
        "- `reviewer`: your name. `date`: YYYY-MM-DD.",
        "- You review as a **stand-in, not a clinician** (ADR 0005). Never describe this as",
        "  clinical sign-off.",
        "- Apply with `uv run python -m datasets.tools review-apply "
        + f"datasets/review/{csv_path.name}`.",
        "",
        "| id | text | label | urgency | category | citation |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        cells = [
            r[c].replace("|", "\\|").replace("\n", " ") for c in LABEL_COLUMNS if c != "sha256"
        ]
        md.append("| " + " | ".join(cells) + " |")
    (out_dir / f"{stem}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return csv_path


def apply(
    csv_path: Path, name: str | None = None, role: str = "stand-in", base: Path = DATASETS_DIR
) -> dict[str, int]:
    """Write completed decisions into the manifest's review fields. Incomplete rows are skipped;
    malformed rows or stale hashes refuse the whole sheet."""
    if role not in ("stand-in", "clinician"):
        raise DatasetError("role must be stand-in or clinician")
    name = name or csv_path.stem.split("_")[0]
    ds = Dataset.load(name, base)
    by_id = {r["id"]: r for r in ds.manifest["items"]}
    with csv_path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    errors, updates = [], []
    for n, row in enumerate(rows, 2):
        decision = (row.get("decision") or "").strip().lower()
        reviewer = (row.get("reviewer") or "").strip()
        day = (row.get("date") or "").strip()
        comment = (row.get("comment") or "").strip()
        if not (decision or reviewer or day or comment):
            continue  # not reviewed yet
        rec = by_id.get(row["id"])
        if rec is None:
            errors.append(f"line {n}: unknown id {row['id']}")
            continue
        if rec["sha256"] != row["sha256"]:
            errors.append(f"line {n}: {row['id']} changed since the sheet was exported")
        if decision not in ("accept", "flag"):
            errors.append(f"line {n}: decision must be accept or flag")
        if not reviewer:
            errors.append(f"line {n}: reviewer missing")
        if not _DATE.match(day) or date.fromisoformat(day) > date.today():
            errors.append(f"line {n}: date must be YYYY-MM-DD, not in the future")
        if decision == "flag" and not comment:
            errors.append(f"line {n}: a flag needs a comment")
        updates.append((rec, decision, comment, reviewer, day))
    if errors:
        raise DatasetError("review sheet refused:\n  " + "\n  ".join(errors))
    for rec, decision, comment, reviewer, day in updates:
        rec.update(
            reviewed_by=reviewer,
            reviewer_role=role,
            review_date=day,
            review_decision=decision,
            review_comment=comment,
        )
    ds.write()
    counts = {"accept": 0, "flag": 0}
    for _, decision, *_ in updates:
        counts[decision] += 1
    return counts
