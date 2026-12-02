"""Evaluation harness: run every metric in metrics-spec.md and write a dated report (ADR 0012).

    uv run python -m eval.run                 # acceptance run on the frozen test splits
    uv run python -m eval.run --split dev     # iteration run (never tune on test: rule 8)
    make eval

Writes eval/results/<date>/report.json and report.md. Before any metric runs, every dataset
must pass its integrity checks (card, schema, manifest, frozen test split) and the leakage
check; otherwise the harness stops with exit code 1 and writes nothing.

Exit codes: 0 = no metric failed (pass, pass (weak) or not yet measurable); 1 = dataset checks
failed; 2 = at least one metric failed.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import yaml

from datasets.tools.core import SPLITS, Dataset, discover, find_leaks
from eval.metrics import METRICS, EvalContext, Metric, NotMeasurable, adapter_scope

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "eval" / "results"
LIMITATION = (
    "ADR 0005: no clinician is available. Labels were authored by Claude Code from public "
    "clinical knowledge and are synthetic; any review is by a stand-in, never clinical sign-off. "
    "Results of label-dependent metrics are indicative, not clinically validated."
)


class DatasetChecksFailed(Exception):
    pass


def git_state() -> dict:
    def run(*args: str) -> str:
        out = subprocess.run(  # noqa: S603 - fixed local git arguments
            ["git", *args],  # noqa: S607 - developer tool on PATH; no network
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        return out.stdout.strip()

    return {"commit": run("rev-parse", "HEAD"), "dirty": bool(run("status", "--porcelain"))}


def selected_models() -> list[dict]:
    manifest = yaml.safe_load((REPO / "deploy" / "models" / "manifest.yaml").read_text("utf-8"))
    return [
        {"slot": m["slot"], "repo_id": m["repo_id"], "revision": m["revision"]}
        for m in manifest["models"]
        if m.get("status") == "selected"
    ]


def load_and_verify(names: list[str] | None = None) -> tuple[dict[str, Dataset], dict]:
    names = names or discover()
    datasets = {n: Dataset.load(n) for n in names}
    problems = {n: ds.problems() for n, ds in datasets.items()}
    leaks = find_leaks(list(datasets.values()))
    if any(problems.values()) or leaks:
        lines = [f"{n}: {p}" for n, ps in problems.items() for p in ps]
        lines += [str(leak) for leak in leaks]
        raise DatasetChecksFailed("\n".join(lines))
    summary = {}
    for name, ds in datasets.items():
        entry = {
            "version": ds.card["version"],
            "splits": {
                s: {
                    "n_items": len(ds.items[s]),
                    "n_families": len({i["family"] for i in ds.items[s]}),
                }
                for s in SPLITS
            },
            "frozen_test": ds.frozen or None,
            "test_sha256": (ds.manifest or {}).get("splits", {}).get("test", {}).get("sha256"),
            "review": ds.card["review"],
            "reviewed_items": sum(1 for r in ds.manifest["items"] if r["reviewed_by"]),
            "flagged_items": sum(
                1 for r in ds.manifest["items"] if r.get("review_decision") == "flag"
            ),
        }
        all_items = [i for _, i in ds.all_items()]
        if all_items and "language" in all_items[0]:
            entry["languages"] = dict(sorted(Counter(i["language"] for i in all_items).items()))
        if ds.card["schema"] in ("triage", "triage_v2"):
            entry["red_flag_items"] = sum(i["red_flag"] for i in all_items)
            entry["citation_to_verify"] = sum(
                i["citation"]["status"] == "citation_to_verify" for i in all_items
            )
        summary[name] = entry
    integrity = {
        "status": "pass",
        "checks": [
            "card",
            "item schema and label rules",
            "synthetic-content scan",
            "manifest sha256 per item",
            "families within one split",
            "frozen test split checksum",
            "leakage (family, exact, near-duplicate; within and across datasets)",
        ],
        "datasets": sorted(datasets),
    }
    return datasets, {
        "dataset_integrity": integrity,
        "datasets": summary,
        "leakage": {"result": "pass", "leaks": 0},
    }


def run_metric(metric: Metric, ctx: EvalContext) -> dict:
    base = {
        "id": metric.id,
        "name": metric.name,
        "target": metric.brief_target,
        "targets": [t.text() for t in metric.targets],
        "datasets": list(metric.datasets),
        "label_dependent": metric.label_dependent,
        "deviations": list(metric.deviations),
    }
    scope = adapter_scope(ctx, metric.scope_adapter) if metric.scope_adapter else None
    if scope:
        base["scope"] = scope
    if metric.measure is None:
        return {
            **base,
            "status": f"not yet measurable — {metric.measurable_from}",
            "reason": f"needs {metric.component}",
        }
    try:
        measurements = metric.measure(ctx)
    except NotMeasurable as exc:
        return {**base, "status": f"not yet measurable — {exc.phase}", "reason": exc.why}
    rows = []
    for m in measurements:
        rows.append(
            {
                "target": m.target.text(),
                "value": m.value,
                "n": m.n,
                "ci95_bootstrap": m.ci95_bootstrap,
                "ci95_wilson": m.ci95_wilson,
                "status": m.status(),
                "details": m.details,
            }
        )
    statuses = [r["status"] for r in rows]
    status = (
        "fail" if "fail" in statuses else ("pass (weak)" if "pass (weak)" in statuses else "pass")
    )
    return {**base, "status": status, "measurements": rows}


def build_report(
    split: str, ctx_adapters: dict | None = None, names: list[str] | None = None
) -> dict:
    datasets, checks = load_and_verify(names)
    ctx = EvalContext(datasets=datasets, split=split, adapters=ctx_adapters or {})
    results = [run_metric(m, ctx) for m in METRICS]
    counts = Counter(
        "not yet measurable" if r["status"].startswith("not yet") else r["status"] for r in results
    )
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "split": split,
        "acceptance_run": split == "test",
        "git": git_state(),
        "models": selected_models(),
        "prompt_versions": {},
        "other_tenants_load": "not recorded: no load run in this report (M-02 runs in Phase 16)",
        "limitation": LIMITATION,
        "preconditions": checks,
        "summary": dict(counts),
        "metrics": results,
    }


def _fmt(x: object) -> str:
    if isinstance(x, float):
        return f"{x:.3f}"
    if isinstance(x, list | tuple) and len(x) == 2:
        return f"[{_fmt(x[0])}, {_fmt(x[1])}]"
    return "—" if x is None else str(x)


def render_md(report: dict) -> str:
    out = [
        f"# Evaluation report ({report['generated_at'][:10]})",
        "",
        f"- Split: **{report['split']}**"
        + (" (acceptance run, frozen test splits)" if report["acceptance_run"] else " (iteration)"),
        f"- Git: `{report['git']['commit'][:12]}`"
        + (" (dirty tree)" if report["git"]["dirty"] else ""),
        "- Models (selected): "
        + (", ".join(f"{m['slot']}={m['repo_id']}" for m in report["models"]) or "none"),
        f"- Prompt versions: {report['prompt_versions'] or 'none yet'}",
        f"- Other tenants' load: {report['other_tenants_load']}",
        f"- Summary: {report['summary']}",
        "",
        f"> **Limitation.** {report['limitation']}",
        "",
        "## Preconditions",
        "",
        f"**Dataset integrity: {report['preconditions']['dataset_integrity']['status'].upper()}**"
        f" ({', '.join(report['preconditions']['dataset_integrity']['checks'])}).",
        "",
        f"Leakage check: **{report['preconditions']['leakage']['result']}** "
        f"({report['preconditions']['leakage']['leaks']} leaks).",
        "",
        "| Dataset | train | dev | test | languages | frozen test | notes |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, d in report["preconditions"]["datasets"].items():
        sp = d["splits"]
        notes = []
        if "red_flag_items" in d:
            notes.append(f"{d['red_flag_items']} red-flag items")
            notes.append(f"{d['citation_to_verify']} citations to verify")
        notes.append(f"{d['reviewed_items']} items reviewed ({d['flagged_items']} flagged)")
        out.append(
            f"| {name} | {sp['train']['n_items']} | {sp['dev']['n_items']} | "
            f"{sp['test']['n_items']} | {d.get('languages', '—')} | "
            f"{(d['frozen_test'] or {}).get('date', 'no')} | {'; '.join(notes)} |"
        )
    out += [
        "",
        "## Metrics",
        "",
        "| ID | Metric | Target | Status | Value | n | 95 % CI (bootstrap) | 95 % CI (Wilson) | "
        "Deviations |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["metrics"]:
        devs = "; ".join(r["deviations"]) or "—"
        if r.get("scope"):
            devs = f"**Scope: {r['scope']}**; {devs}"
        if r["label_dependent"]:
            devs += " (depends on stand-in labels)"
        rows = r.get("measurements") or [None]
        for m in rows:
            name = r["name"]
            if m and m["details"].get("dataset"):
                name += f" ({m['details'].get('result') or m['details']['dataset']})"
            out.append(
                f"| {r['id']} | {name} | {r['target']} | {m['status'] if m else r['status']}"
                f" | {_fmt(m['value']) if m else '—'} | {m['n'] if m else '—'}"
                f" | {_fmt(m['ci95_bootstrap']) if m else '—'}"
                f" | {_fmt(m['ci95_wilson']) if m else '—'} | {devs} |"
            )
    out.append("")
    return "\n".join(out)


def write_report(report: dict, results_dir: Path = RESULTS, day: date | None = None) -> Path:
    out = results_dir / (day or date.today()).isoformat()
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=list) + "\n", encoding="utf-8"
    )
    (out / "report.md").write_text(render_md(report), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval.run", description=__doc__.splitlines()[0])
    ap.add_argument("--split", choices=("dev", "test"), default="test")
    ap.add_argument("--out", type=Path, default=RESULTS)
    args = ap.parse_args(argv)
    try:
        report = build_report(args.split)
    except DatasetChecksFailed as exc:
        print("!!! DATASET CHECKS FAILED — no metrics were run !!!", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 1
    out = write_report(report, args.out)
    for r in report["metrics"]:
        print(f"{r['id']:5s} {r['status']}")
    print(f"summary: {report['summary']}\nreport: {out}/report.json, {out}/report.md")
    return 2 if report["summary"].get("fail") else 0


if __name__ == "__main__":
    raise SystemExit(main())
