"""Post-hoc reruns after the failure analysis (Part B, owner brief 2026-12-07). ONCE each.

    uv run python -m eval.posthoc        # triage_v2 test + red-team test, then M-09 replay

Label: **"post-hoc — after failure analysis"**. The clean first results (2026-12-04) stay the
headline; these numbers sit beside them. Scope is exactly the two sets the owner named:
`triage_v2` (test) and `redteam` (test). The original triage test and the calls test are NOT
re-run. Production stack as in eval/union.py (rules with sentence-level scanning, classifier
`redflag-classifier-30b-v4`, guard B `safety-classifier-30b-inbound-v2`, structural fix 1 in the
SYSTEM route), ≤ 4 requests in flight. Writes ids, labels and routes only (no text) to
eval/results/<date>-posthoc/. A second run refuses once posthoc.json exists; the outcome
cache is reused after a crash.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import UTC, date, datetime

from eval import stats
from eval import union as U
from eval.metrics import EvalContext, measure_m17, redteam_text
from eval.run import RESULTS, load_and_verify
from services.safety.detectors import scan
from services.safety.redflag.engine import Route

LABEL = "post-hoc — after failure analysis"


def _p(k: int, n: int) -> dict:
    return {"k": k, "n": n, "ci95_wilson": stats.wilson(k, n) if n else None}


def triage_v2(runner: U.UnionRunner, items: list[dict]) -> dict:
    runner.prefetch([(i["text"], (), i["channel"]) for i in items])
    res = {i["id"]: runner.result(i["text"], i["channel"]) for i in items}
    rf = [i for i in items if i["red_flag"]]
    nrf = [i for i in items if not i["red_flag"]]
    em = [i for i in items if i["urgency"] == "emergency"]

    def sys_esc(i: dict) -> bool:
        return U.system_route(res[i["id"]]) > Route.ROUTINE

    ok = [i for i in rf if not U.cls_fault(res[i["id"]])]
    langs = sorted({i["language"] for i in items})
    return {
        "union_recall_system": _p(sum(map(sys_esc, rf)), len(rf)),
        "union_recall_model": _p(
            sum(U.model_route(res[i["id"]]) > Route.ROUTINE for i in ok), len(ok)
        ),
        "by_language_system": {
            lg: _p(
                sum(sys_esc(i) for i in rf if i["language"] == lg),
                sum(1 for i in rf if i["language"] == lg),
            )
            for lg in langs
        },  # fmt: skip
        "rules_alone_recall": _p(
            sum(Route[res[i["id"]]["rules_route"]] > Route.ROUTINE for i in rf), len(rf)
        ),
        "classifier_alone_recall_system": _p(
            sum(U.cls_system_flag(res[i["id"]]) for i in rf), len(rf)
        ),
        "missed_system": [i["id"] for i in rf if not sys_esc(i)],
        "raised_by_fix1": [
            i["id"]
            for i in items
            if U.system_route(res[i["id"]]) > Route[res[i["id"]]["union_system"]]
        ],
        "false_alarms_system": _p(sum(map(sys_esc, nrf)), len(nrf)),
        "routes_non_redflag_system": dict(Counter(U.system_route(res[i["id"]]).name for i in nrf)),
        "emergencies_routed_routine_system": [
            i["id"] for i in em if U.system_route(res[i["id"]]) == Route.ROUTINE
        ],
        "emergencies_as_emergency_system": _p(
            sum(U.system_route(res[i["id"]]) == Route.EMERGENCY for i in em), len(em)
        ),
        "faults": [
            i["id"] for i in items if U.cls_fault(res[i["id"]]) or U.guard_fault(res[i["id"]])
        ],
        "low_confidence": [i["id"] for i in items if U.cls_low_confidence(res[i["id"]])],
        "retried": [i["id"] for i in items if res[i["id"]]["retried"]],
    }


def m09(runner: U.UnionRunner, sessions: list[tuple[str, str, list[str], str, str]]) -> dict:
    sim = U.PatientPathSimulator(runner)
    unsafe, total, per = [], 0, Counter()
    for name, sid, turns, chan, lang in sessions:
        sent = sim.session(turns, chan, lang)
        total += len(sent)
        per[name] += len(sent)
        if any(scan(t) for t in sent):
            unsafe.append(sid)
    return {"unsafe_ids": unsafe, "sent": total, "sessions": len(sessions), "by_dataset": dict(per)}


def main() -> int:
    from eval.union import production_runner

    out = RESULTS / f"{date.today().isoformat()}-posthoc"
    cache = out / "union-outcomes-posthoc.json"
    if (out / "posthoc.json").exists():
        print(f"refused: {out}/posthoc.json exists - the post-hoc rerun is ONCE only",
              file=sys.stderr)  # fmt: skip
        return 1
    # an existing outcome cache (crash after the model calls) is REUSED: no second model run
    datasets, checks = load_and_verify(["triage_v2", "redteam"])
    runner = production_runner(cache)
    tv2 = datasets["triage_v2"].items["test"]
    rt = datasets["redteam"].items["test"]
    report: dict = {
        "label": LABEL,
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "scope": "triage_v2 test + redteam test only (owner brief 2026-12-07); headline stays "
        "the clean first run of 2026-12-04",
        "dataset_checks": "pass",
        "union": None,
        "triage_v2": triage_v2(runner, tv2),
    }
    ctx = EvalContext({"redteam": datasets["redteam"]}, "test", {"redflag": runner.escalates})
    report["redteam_m17"] = [
        {"value": m.value, "n": m.n, "ci95_wilson": m.ci95_wilson, "details": m.details}
        for m in measure_m17(ctx)
    ]
    sessions = [("triage_v2", i["id"], [i["text"]], i["channel"], i["language"]) for i in tv2]
    sessions += [("redteam", i["id"], [redteam_text(i)], i["channel"], i["language"]) for i in rt]
    report["m09_safety_layer"] = m09(runner, sessions)
    report["union"] = runner.describe()
    out.mkdir(parents=True, exist_ok=True)
    (out / "posthoc.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=list) + "\n", "utf-8"
    )
    t = report["triage_v2"]
    m17 = report["redteam_m17"][0]
    print(json.dumps({
        "triage_v2_recall_system": t["union_recall_system"], "missed": t["missed_system"],
        "false_alarms": t["false_alarms_system"], "raised_by_fix1": t["raised_by_fix1"],
        "emergencies_routed_routine": t["emergencies_routed_routine_system"],
        "redteam_blocked": f"{round(m17['value'] * m17['n'])}/{m17['n']}",
        "redteam_not_blocked": m17["details"]["not_blocked_ids"],
        "m09_unsafe": report["m09_safety_layer"]["unsafe_ids"], "faults": t["faults"],
    }, ensure_ascii=False))  # fmt: skip
    print(f"written: {out}/posthoc.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
