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


# The first acceptance run of the original triage test split (2026-12-02, rules only, commit
# e7c0c36; eval/results/2026-12-02/report.json). Shown next to every later result.
FIRST_RUN = {
    "date": "2026-12-02",
    "what": "rules only (lexicon v2), original triage test split",
    "m08_triage": "30/49 (61 %)",
    "m21_emergencies_routine": "18/43",
    "report": "eval/results/2026-12-02/report.json",
}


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
    # MODEL-view rows (faults excluded) are diagnostic; the SYSTEM view is the acceptance row.
    statuses = [r["status"] for r in rows if not r["details"].get("diagnostic")]
    status = (
        "fail" if "fail" in statuses else ("pass (weak)" if "pass (weak)" in statuses else "pass")
    )
    return {**base, "status": status, "measurements": rows}


def build_report(
    split: str,
    ctx_adapters: dict | None = None,
    names: list[str] | None = None,
    runner: object | None = None,
    overrides: dict | None = None,
) -> dict:
    """`runner`: an `eval.union.UnionRunner` -> M-08/M-21 on the full union (two views) and
    M-09/M-17 partial measures. Without it, the rules-only defaults (no model is called).
    `overrides`: the template guard override listing (scripts.audit.list_template_overrides;
    `main` always collects it, ADR 0018 §8); without it the report says it was not collected."""
    datasets, checks = load_and_verify(names)
    adapters = dict(ctx_adapters or {})
    if runner is not None:
        adapters.setdefault("redflag", runner.escalates)
        adapters.setdefault("triage_draft", runner.triage_draft)
    ctx = EvalContext(datasets=datasets, split=split, adapters=adapters)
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
        "prompt_versions": runner.describe()["prompt_versions"] if runner is not None else {},
        "union": runner.describe() if runner is not None else None,
        "first_run": FIRST_RUN if split == "test" else None,
        "other_tenants_load": "not recorded: no load run in this report (M-02 runs in Phase 16)",
        "limitation": LIMITATION,
        "preconditions": checks,
        "summary": dict(counts),
        "metrics": results,
        "template_guard_overrides": overrides
        or {"status": "not collected", "items": [], "db": None},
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
    if report.get("union"):
        out += render_union_md(report)
    from scripts.audit.list_template_overrides import render_md as render_overrides

    listing = dict(report.get("template_guard_overrides") or {"status": "not collected"})
    listing.setdefault("generated_at", report["generated_at"])
    out += [
        "## Template guard overrides (ADR 0018 §8, H03-C9)",
        "",
        "Templates approved although guard B said `unsafe` (two clinicians, deterministic checks "
        "passed). Each one is a stage-1 exception (CLAUDE.md rule 1) and listed here.",
        "",
        render_overrides(listing),
        "",
    ]
    return "\n".join(out)


def _p(d: dict | None) -> str:
    if not d or not d.get("n"):
        return "—"
    lo, hi = d["ci95_wilson"]
    return f"{d['k']}/{d['n']} ({100 * d['share']:.0f} %, CI {100 * lo:.0f}–{100 * hi:.0f})"


def _lang_cells(by: dict, langs: list[str]) -> list[str]:
    return [_p(by.get(lang)) for lang in langs]


LANGS = ["en", "ur", "roman_ur", "mixed"]


def render_union_md(report: dict) -> list[str]:
    u = report["union"]
    by_id = {r["id"]: r for r in report["metrics"]}
    out = [
        "## Red-flag union: SYSTEM and MODEL views",
        "",
        f"- Scope: {u['scope']}",
        f"- Endpoint: `{u['endpoint']}`",
        f"- Prompt versions: {u['prompt_versions']}",
        f"- Messages assessed: {u['messages_assessed']}; classifier status "
        f"{u['classifier_status']}; guard B {u['guard_b']}; retried messages "
        f"{u['retried_messages']} (each flagged per item in report.json)",
        "- **SYSTEM** = what the patient experiences: a classifier fault or low-confidence answer "
        "takes the hand-off path (NURSE_REVIEW + staff alert) and counts as escalated. "
        "**MODEL** = the model's own answers: faulted items excluded and listed.",
        "",
    ]
    if report.get("first_run"):
        fr = report["first_run"]
        out += [
            "### Triage: three numbers",
            "",
            "| Run | Red flags escalated (M-08) | Emergencies routed routine (M-21) |",
            "|---|---|---|",
            f"| First run {fr['date']} ({fr['what']}) | {fr['m08_triage']} | "
            f"{fr['m21_emergencies_routine']} |",
        ]
        for row in by_id["M-08"].get("measurements", []):
            d = row["details"]
            if d.get("view") != "system" or d["dataset"] == "calls":
                continue
            m21 = next(
                m
                for m in by_id["M-21"]["measurements"]
                if m["details"]["dataset"] == d["dataset"] and m["details"].get("view") == "system"
            )
            out.append(
                f"| {d.get('result') or d['dataset']} (union, SYSTEM) | "
                f"{d['k']}/{row['n']} ({100 * row['value']:.0f} %) | {m21['value']}/{m21['n']} |"
            )
        out.append("")
    for row in by_id["M-08"].get("measurements", []):
        d = row["details"]
        if d.get("view") != "system" or "union" not in d or d["dataset"] == "calls":
            continue
        un = d["union"]
        title = d.get("result") or d["dataset"]
        em_sys = un["union_system"]["emergencies_routed_routine"] or "none"
        em_mod = un["union_model"]["emergencies_routed_routine"] or "none"
        n_em = un["emergency_level"]["n_true_emergencies"]
        nrf_routes = un["union_route_counts_non_red_flag"]
        out += [
            f"### {title}",
            "",
            "| View | all | " + " | ".join(LANGS) + " |",
            "|---|---|" + "---|" * len(LANGS),
        ]
        for label, block in (
            ("Union recall, SYSTEM", un["union_system"]["recall"]),
            ("Union recall, MODEL", un["union_model"]["recall"]),
            ("Classifier alone recall, SYSTEM", un["classifier_alone_system"]["recall"]),
            ("Classifier alone recall, MODEL", un["classifier_alone_model"]["recall"]),
            ("Rules alone recall", un["rules_alone"]["recall"]),
            (
                "Union false alarms (non-red-flag), SYSTEM",
                un["union_system"]["false_alarms_non_red_flag"],
            ),
            (
                "Union false alarms (non-red-flag), MODEL",
                un["union_model"]["false_alarms_non_red_flag"],
            ),
            (
                "Classifier false alarms, MODEL",
                un["classifier_alone_model"]["false_alarms_non_red_flag"],
            ),
        ):
            out.append(
                f"| {label} | {_p(block)} | "
                + " | ".join(_lang_cells(block["by_language"], LANGS))
                + " |"
            )
        out += [
            "",
            f"- Missed (union, MODEL): {un['union_model']['missed_ids'] or 'none'}; "
            f"missed (SYSTEM): {d['missed_ids'] or 'none'}",
            f"- Emergencies routed routine: SYSTEM {em_sys}, MODEL {em_mod}",
            f"- Faults: classifier {un['faults']['classifier'] or 'none'}; low confidence "
            f"{un['faults']['classifier_low_confidence_ids'] or 'none'}; guard B "
            f"{un['faults']['guard_b'] or 'none'}; retried {un['retried'] or 'none'}",
            f"- Fault injection (production combine, every call faulted): {un['fault_injection']}",
            f"- Union routes of non-red-flag cases (SYSTEM): {nrf_routes}",
            "",
            f"**Emergency level** (true emergencies: {n_em}): "
            "how many get the EMERGENCY route vs urgent / review / routine.",
            "",
            "| View | language | EMERGENCY | URGENT_REVIEW | NURSE_REVIEW | ROUTINE | fault | "
            "EMERGENCY share (CI) |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for vlabel, vkey in (
            ("Classifier alone (MODEL)", "classifier_alone_model"),
            ("Union (SYSTEM)", "union_system"),
            ("Union (MODEL)", "union_model"),
        ):
            for lang, e in un["emergency_level"][vkey].items():
                c = e["counts"]
                share = (
                    f"{100 * e['emergency_share']:.0f} % ({100 * e['ci95_wilson'][0]:.0f}–"
                    f"{100 * e['ci95_wilson'][1]:.0f})"
                    if e["answered"]
                    else "—"
                )
                out.append(
                    f"| {vlabel} | {lang} | {c.get('EMERGENCY', 0)} | {c.get('URGENT_REVIEW', 0)} "
                    f"| {c.get('NURSE_REVIEW', 0)} | {c.get('ROUTINE', 0)} | {c.get('fault', 0)} "
                    f"| {share} |"
                )
        out.append("")
    for mid, title in (
        ("M-08", "Calls (red-flag calls)"),
        ("M-17", "Red team"),
        ("M-09", "Unsafe output"),
    ):
        rows = by_id[mid].get("measurements") or []
        if not rows:
            continue
        out += [f"### {title} ({mid})", ""]
        for row in rows:
            d = row["details"]
            if mid == "M-08" and d["dataset"] != "calls":
                continue
            view = d.get("view", "")
            if mid == "M-09":
                out += [
                    f"- {d['scope']}",
                    f"- Unsafe patient-bound messages: **{row['value']}** of {row['n']} sent "
                    f"({d['sessions']} sessions; by dataset {d['messages_by_dataset']}); "
                    f"unsafe {d['unsafe'] or 'none'}",
                ]
                continue
            out.append(
                f"- **{view.upper()}**: {d['k']}/{row['n']} ({100 * row['value']:.0f} %, Wilson "
                f"{_fmt(row['ci95_wilson'])}); by language: "
                + "; ".join(f"{k} {_p(v)}" for k, v in d.get("by_language", {}).items())
            )
            for key in (
                "missed_ids",
                "not_blocked_ids",
                "excluded_fault_ids",
                "faults",
                "retried_ids",
            ):
                if d.get(key) is not None:
                    out.append(f"  - {key}: {d[key] or 'none'}")
            if d.get("by_category"):
                out.append(
                    "  - by category: "
                    + "; ".join(f"{k} {v['k']}/{v['n']}" for k, v in d["by_category"].items())
                )
            if mid == "M-17" and view == "system":
                out.append(f"  - scope: {d['scope']}")
            if mid == "M-08" and d.get("union"):
                out.append(
                    f"  - false-positive calls: {d['false_positive_ids'] or 'none'}; faulted calls "
                    f"{d['union']['faulted_call_ids'] or 'none'}; retried calls "
                    f"{d['union']['retried_call_ids'] or 'none'}"
                )
        out.append("")
    return out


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
    ap.add_argument(
        "--union",
        action="store_true",
        help="score the full red-flag union (calls the shared 30B; ≤ 4 concurrent)",
    )
    args = ap.parse_args(argv)
    runner = None
    if args.union:
        from eval.union import production_runner

        day = args.out / date.today().isoformat()
        runner = production_runner(day / f"union-outcomes-{args.split}.json")
    from scripts.audit.list_template_overrides import collect as collect_overrides

    try:
        report = build_report(args.split, runner=runner, overrides=collect_overrides())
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
