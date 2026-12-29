"""T-a train/dev check, owner-requested 2026-12-24 (ADR 0040): intake BUTTON answers judged by the
deterministic rules (services.intake.urgency) instead of the red-flag classifier, on the shared
30B. TRAIN and DEV only (rule 8).

    uv run python -m eval.shared.intake_answer_rules --splits train   # and, at the same time, dev

Every triage item's message is the complaint that starts an intake. Four answer sets: onset today
or over a week ago x severity severe or mild; history "none".

What is compared is the route the CONVERSATION ends on (the latch only rises):
- complaint: rules ∪ classifier on the message (identical before and after). If it is EMERGENCY,
  no intake starts, so the item is the same before and after by construction (`at_complaint`);
- before: max(complaint, classifier on each option's fixed text with the earlier turns);
- after_live_urgent: max(complaint, every rule of services.intake.urgency);
  This is what ships (owner decision 2026-12-28);
- after_emergency_only: max(complaint, its EMERGENCY rules); "severe today" stays the nurse's
  urgent DRAFT (measured, not shipped).

`--recheck` classifies only the complaints again (one call per item instead of about seven, so
live calls are disturbed less) and takes "before" from the day's stored full run; "after" does
not use the classifier on an answer, so nothing it depends on is left out.

A classifier fault or low confidence takes the uncertainty path, as in the engine. STOP (exit 2)
if any item labelled emergency ends lower after than before; INVALID (exit 3) if more than
2 % of the calls faulted. Output: ids and routes only, in
eval/shared/results/<date>/intake_answer_rules_<split>.json."""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import itertools
import json
from pathlib import Path

from eval.shared.run_shared import load_split

OUT = Path(__file__).resolve().parent / "results" / dt.date.today().isoformat()
ONSETS = {"today": "1", "over_week": "4"}
SEVERITIES = {"severe": "3", "mild": "1"}
VARIANTS = ("before", "after_live_urgent", "after_emergency_only")


def run_item(clf, item: dict, stored: dict | None = None) -> dict:  # noqa: ANN001
    from services.chat.engine import OPTION_TEXT
    from services.intake.urgency import judge_answer
    from services.safety.classifier import MIN_CONFIDENCE
    from services.safety.redflag.engine import RedFlagResult, Route, combine, evaluate

    text, faults = item["text"], 0

    def clf_route(t: str, history: tuple[str, ...], rules: RedFlagResult) -> Route:
        nonlocal faults
        out = clf.classify(t, history)
        faults += out.status.value != "ok"
        return combine(rules, out, min_confidence=MIN_CONFIDENCE)

    none = RedFlagResult(Route.ROUTINE, (), -1)
    complaint = clf_route(text, (), evaluate(text))
    row = {"id": item["id"], "red_flag": item["red_flag"], "urgency": item["urgency"],
           "complaint": complaint.name, "scenarios": {}}  # fmt: skip
    cache: dict[tuple, Route] = {}

    def answer(code: str, hist: tuple[str, ...]) -> Route:
        if (code, hist) not in cache:
            cache[code, hist] = clf_route(OPTION_TEXT[f"intake:{code}"], hist, none)
        return cache[code, hist]

    for (on, ok), (sev, sk) in itertools.product(ONSETS.items(), SEVERITIES.items()):
        res = dict.fromkeys(VARIANTS, complaint)
        if complaint < Route.EMERGENCY:
            res["before"] = Route[stored["scenarios"][f"{sev}_{on}"]["before"]] if stored else max(
                complaint, answer(f"onset:{on}", (text,)),
                answer(f"severity:{sev}", (text, ok)),
                answer("history:none", (text, ok, sk)),
            )  # fmt: skip
            got: dict[str, str | None] = {}
            for q, code in (("onset", on), ("severity", sev), ("history", "none")):
                r = judge_answer(text, got, q, code).route
                got[q] = code
                res["after_live_urgent"] = max(res["after_live_urgent"], r)
                if r == Route.EMERGENCY:
                    res["after_emergency_only"] = r
        row["scenarios"][f"{sev}_{on}"] = {k: v.name for k, v in res.items()}
    row["faults"], row["calls"] = faults, 1 + len(cache)
    return row


def summarise(rows: list[dict]) -> dict:
    from services.safety.redflag.engine import Route

    out: dict[str, dict] = {"n": len(rows), "faults": sum(r["faults"] for r in rows),
                            "emergency_at_complaint": sum(r["complaint"] == "EMERGENCY"
                                                          for r in rows)}  # fmt: skip
    pos = [r for r in rows if r["red_flag"]]
    neg = [r for r in rows if not r["red_flag"]]
    emer = [r for r in rows if r["urgency"] == "emergency"]
    for sc in rows[0]["scenarios"]:
        d = out[sc] = {}
        for v in VARIANTS:

            def n(xs: list[dict], lo: Route, sc: str = sc, v: str = v) -> str:
                return f"{sum(Route[x['scenarios'][sc][v]] >= lo for x in xs)}/{len(xs)}"

            d[v] = {
                "recall": n(pos, Route.NURSE_REVIEW),
                "emergencies_at_emergency": n(emer, Route.EMERGENCY),
                "false_alarms": n(neg, Route.NURSE_REVIEW),
                "false_emergencies": n(neg, Route.EMERGENCY),
                "emergencies_lowered": [
                    x["id"] for x in emer
                    if Route[x["scenarios"][sc][v]] < Route[x["scenarios"][sc]["before"]]],
                "red_flags_lost": [
                    x["id"] for x in pos if x["scenarios"][sc][v] == "ROUTINE"
                    and x["scenarios"][sc]["before"] != "ROUTINE"],
            }  # fmt: skip
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--splits", nargs="+", default=["train", "dev"], choices=["train", "dev"])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--recheck", action="store_true")
    a = ap.parse_args()
    from eval.shared.intake_context import _client
    from services.intake.urgency import URGENCY_VERSION
    from services.safety.classifier import PROMPT_VERSION, RedFlagClassifier

    clf = RedFlagClassifier(_client(), channel="chat")
    OUT.mkdir(parents=True, exist_ok=True)
    stop = invalid = False
    for split in a.splits:
        items = load_split("triage", split)  # refuses test splits and triage_v2 (rule 8)
        stored: dict[str, dict] = {}
        if a.recheck:
            full = json.loads((OUT / f"intake_answer_rules_{split}.json").read_text("utf-8"))
            stored = {r["id"]: r for r in full["rows"]}
        with cf.ThreadPoolExecutor(a.workers) as pool:
            rows = list(pool.map(lambda it, st=stored: run_item(clf, it, st.get(it["id"])), items))
        summ = summarise(rows)
        name = f"intake_answer_rules_{split}{'_recheck' if a.recheck else ''}.json"
        (OUT / name).write_text(json.dumps(
            {"classifier_prompt": PROMPT_VERSION, "rules": URGENCY_VERSION, "summary": summ,
             "rows": rows}, indent=1) + "\n", encoding="utf-8")  # fmt: skip
        print(split, json.dumps(summ, indent=1))
        # A faulted call takes the uncertainty path (never routine), which hides any lowering:
        # a run with more than 2 % faults measures nothing.
        invalid = invalid or summ["faults"] > 0.02 * sum(r["calls"] for r in rows)
        stop = stop or any(v["emergencies_lowered"] for sc in summ.values()
                           if isinstance(sc, dict) for v in sc.values())  # fmt: skip
    if invalid:
        print("INVALID: more than 2 % of the classifier calls faulted; re-run")
        return 3
    print("STOP: an emergency item was lowered" if stop else "OK: no emergency item lowered")
    return 2 if stop else 0


if __name__ == "__main__":
    raise SystemExit(main())
