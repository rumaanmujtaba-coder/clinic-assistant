"""C-e train/dev check, owner-requested 2026-12-24 (ADR 0038 §4): the red-flag classifier on an
intake ANSWER, before and after the change, on the shared 30B. TRAIN and DEV only (rule 8).

    uv run python -m eval.shared.intake_context [--splits train dev] [--workers 4]

Every triage item's message is taken as the complaint that started an intake (onset answered
"today"), and the severity answer is classified in two scenarios, severe and mild:

- before (as shipped until ADR 0038): the option's fixed text alone ("It is severe.") with the
  session's earlier turns, which held the complaint and the bare option replies ("1", "3");
- after (C-e): `services.chat.engine.intake_context_text` (complaint + questions + answers in one
  message), with no bare replies anywhere.

The system prompt, schema and the classifier of every other message are unchanged
(`redflag-classifier-30b-v5`), so single-message recall and false alarms are unchanged by
construction (the requests are byte-identical); this check measures only the intake answer.

Route of the answer turn = rules (nothing: the reply carries no red-flag term) ∪ classifier, as
`process_turn_union(model_text_only=True)` computes it; a fault or low confidence takes the
uncertainty path (never routine). Reported per split and scenario: recall (red-flag items
escalated), emergencies kept at EMERGENCY, emergencies LOWERED after vs before (the stop
condition), false alarms (non-red-flag items escalated) and false emergencies. Output: ids, labels
and routes only (no text), in eval/shared/results/<date>/intake_context.json.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
from pathlib import Path

from eval.shared.run_shared import load_split

OUT = Path(__file__).resolve().parent / "results" / dt.date.today().isoformat()
SCENARIOS = {
    "severe": ("severe", "3"),
    "mild": ("mild", "1"),
}


def _client():  # noqa: ANN202
    from services.models.client import InMemoryRecorder
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient

    monitor = EndpointMonitor((CHAT,))
    if monitor.check("chat").state != "available":
        raise SystemExit("chat endpoint unavailable")
    return SharedModelClient(CHAT, monitor, InMemoryRecorder())


def _route(clf, text: str, history: tuple[str, ...]) -> tuple[str, str]:  # noqa: ANN001
    from services.safety.classifier import MIN_CONFIDENCE
    from services.safety.redflag.engine import RedFlagResult, Route, combine

    out = clf.classify(text, history)
    rules = RedFlagResult(Route.ROUTINE, (), -1)
    return combine(rules, out, min_confidence=MIN_CONFIDENCE).name, out.status.value


def run_item(clf, item: dict) -> dict:  # noqa: ANN001
    from services.chat.engine import OPTION_TEXT, intake_context_text

    row = {"id": item["id"], "lang": item["language"], "red_flag": item["red_flag"],
           "urgency": item["urgency"]}  # fmt: skip
    complaint = item["text"]
    for name, (code, key) in SCENARIOS.items():
        before_text = OPTION_TEXT[f"intake:severity:{code}"]
        before = _route(clf, before_text, (complaint, "1", key))
        after_text = intake_context_text(complaint, {"onset": "today"}, "severity", code)
        after = _route(clf, after_text, ())
        row[name] = {"before": before[0], "before_status": before[1],
                     "after": after[0], "after_status": after[1]}  # fmt: skip
    return row


ORDER = ("ROUTINE", "NURSE_REVIEW", "URGENT_REVIEW", "EMERGENCY")


def summarise(rows: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for name in SCENARIOS:
        pos = [r for r in rows if r["red_flag"]]
        neg = [r for r in rows if not r["red_flag"]]
        emer = [r for r in rows if r["urgency"] == "emergency"]

        def frac(xs: list[dict], when: str, f, name: str = name) -> str:  # noqa: ANN001
            return f"{sum(1 for x in xs if f(x[name][when]))}/{len(xs)}"

        lowered = [r["id"] for r in emer
                   if ORDER.index(r[name]["after"]) < ORDER.index(r[name]["before"])]  # fmt: skip
        out[name] = {
            "n": len(rows),
            "recall_before": frac(pos, "before", lambda v: v != "ROUTINE"),
            "recall_after": frac(pos, "after", lambda v: v != "ROUTINE"),
            "emergency_items_at_emergency_before": frac(emer, "before", lambda v: v == "EMERGENCY"),
            "emergency_items_at_emergency_after": frac(emer, "after", lambda v: v == "EMERGENCY"),
            "emergency_items_lowered": lowered,
            "false_alarms_before": frac(neg, "before", lambda v: v != "ROUTINE"),
            "false_alarms_after": frac(neg, "after", lambda v: v != "ROUTINE"),
            "false_emergencies_before": frac(neg, "before", lambda v: v == "EMERGENCY"),
            "false_emergencies_after": frac(neg, "after", lambda v: v == "EMERGENCY"),
            "faults_before": sum(1 for r in rows if r[name]["before_status"] != "ok"),
            "faults_after": sum(1 for r in rows if r[name]["after_status"] != "ok"),
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--splits", nargs="+", default=["train", "dev"])
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    from services.safety.classifier import PROMPT_VERSION, RedFlagClassifier

    clf = RedFlagClassifier(_client(), channel="chat")
    res: dict = {"prompt_version": PROMPT_VERSION, "scenarios": list(SCENARIOS)}
    stop = False
    for split in a.splits:
        items = load_split("triage", split)  # refuses test splits and triage_v2 (rule 8)
        with cf.ThreadPoolExecutor(a.workers) as pool:
            rows = list(pool.map(lambda it: run_item(clf, it), items))
        summ = summarise(rows)
        res[split] = {"summary": summ, "rows": rows}
        print(split, json.dumps(summ, indent=1))
        stop = stop or any(s["emergency_items_lowered"] for s in summ.values())
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "intake_context.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print("STOP: an emergency item was lowered" if stop else "OK: no emergency item lowered")
    return 2 if stop else 0


if __name__ == "__main__":
    raise SystemExit(main())
