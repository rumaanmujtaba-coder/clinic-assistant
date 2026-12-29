"""Natural-language understanding on DEV data only (ADR 0040 §9; owner-run).

    uv run python -m eval.shared.nlu_dev_eval [--workers 3]

Two parts, both text only, through the production prompt, schema and client (shared 30B on DGX-4;
never a 4B model, rule 15; never a test split, rule 8: `load_split` refuses it):
1. `nlu_dev_examples.EXAMPLES` (synthetic; EN, Urdu script, Roman Urdu, mixed) with a fixed
   call state: intent, option, doctor, date and time AFTER the code's own resolution
   (`resolve_reference`, `resolve_doctor`, `resolve_date`), i.e. what the engine would act on;
2. every caller turn of the calls DEV split: intent only, against `expected_intents`.

Reported in all and per language (docs/design/metrics-spec.md, "NLU dev diagnostics"):
- intent accuracy; option / doctor / date / time resolution accuracy;
- WRONG ACTION rate: the code would act on an option, doctor or day the caller did not mean
  (asking "which one did you mean?" is not a wrong action). Target 0;
- clarify rate: a clear reference or doctor that is asked back instead of used;
- latency p50 / p95 with `--workers` requests in flight.
INVALID (exit 3) if more than 2 % of the calls faulted. No state is changed; nothing is sent to
anyone. Output: eval/shared/results/<date>/nlu_dev.json."""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

from eval.shared.nlu_dev_examples import DOCTORS, EXAMPLES, STATES, TODAY

OUT = Path(__file__).resolve().parent / "results" / dt.date.today().isoformat()
MAX_FAULTS = 0.02


def run_example(clf: Any, ex: dict) -> dict:  # noqa: ANN401
    from services.chat import nlu
    from services.chat.understanding import ordinal_in
    from services.voice.provider_match import Provider, best_provider

    state, want, text = STATES[ex["state"]], ex["want"], ex["text"]
    t0 = time.perf_counter()
    o = clf.classify(text, today=TODAY, state=state)
    ms = (time.perf_counter() - t0) * 1000
    row: dict[str, Any] = {"part": "examples", "lang": ex["lang"], "text": text, "ms": round(ms),
                           "status": o.status, "intent": o.intent, "wrong": [],
                           "asked": []}  # fmt: skip
    if o.status != "ok":
        return row
    row["intent_ok"] = o.intent in want["intent"]
    pid, score = best_provider(text, [Provider(uuid.UUID(d.id), d.name, d.name_ur)
                                      for d in state.doctors])  # fmt: skip
    doc = nlu.resolve_doctor((str(pid) if pid else None, score), o, state.doctors)

    def score_ref(what: str, got: nlu.Reference, target: str | None) -> None:
        row[f"{what}_ok"] = (got.ref if got.status == "ok" else None) == target
        if got.status == "ok" and got.ref != target:
            row["wrong"].append(what)
        if got.status != "ok" and target is not None:
            row["asked"].append(what)

    if "option" in want:
        prov = doc.ref if doc.status == "ok" else None
        ref = nlu.resolve_reference(o, state.options, ordinal=ordinal_in(text), provider_id=prov)
        if o.intent == "repeat":  # the engine reads the options again; nothing is picked
            ref = nlu.Reference("none")
        score_ref("option", ref, want["option"])
    if "doctor" in want:
        score_ref("doctor", doc, DOCTORS[want["doctor"]].id if want["doctor"] else None)
    for k in ("date", "time", "specialty"):
        if k in want:
            got = o.slots.get(k)
            row[f"{k}_ok"] = got == want[k]
            if got is not None and got != want[k]:
                row["wrong"].append(k)
    return row


def run_turn(clf: Any, call: dict, i: int, text: str, last: str | None) -> dict:  # noqa: ANN401
    from services.chat.nlu import CallState

    t0 = time.perf_counter()
    o = clf.classify(text, today=TODAY, state=CallState(last))
    row = {"part": "calls_dev", "lang": call["language"], "call": call["id"], "turn": i,
           "ms": round((time.perf_counter() - t0) * 1000), "status": o.status,
           "intent": o.intent}  # fmt: skip
    if o.status == "ok":
        row["expected"] = call["expected_intents"][i]
        row["intent_ok"] = o.intent == row["expected"]
    return row


def _ratio(rows: list[dict], key: str) -> str:
    xs = [r[key] for r in rows if key in r]
    return f"{sum(xs)}/{len(xs)}" if xs else "-"


def summarise(rows: list[dict]) -> dict:
    out: dict[str, Any] = {}
    for part in ("examples", "calls_dev"):
        mine = [r for r in rows if r["part"] == part]
        for lang in ("all", *sorted({r["lang"] for r in mine})):
            rs = [r for r in mine if lang in ("all", r["lang"])]
            ok = [r for r in rs if r["status"] == "ok"]
            s: dict[str, Any] = {"n": len(rs), "faults": len(rs) - len(ok),
                                 "intent": _ratio(ok, "intent_ok")}  # fmt: skip
            if part == "examples":
                s |= {
                    k: _ratio(ok, f"{k}_ok")
                    for k in ("option", "doctor", "date", "time", "specialty")
                }
                s["wrong_actions"] = f"{sum(bool(r['wrong']) for r in ok)}/{len(ok)}"
                s["asked_back"] = f"{sum(bool(r['asked']) for r in ok)}/{len(ok)}"
            out[f"{part}:{lang}"] = s
    ms = sorted(r["ms"] for r in rows if r["status"] == "ok")
    if ms:
        out["latency_ms"] = {"p50": round(statistics.median(ms)),
                             "p95": ms[min(len(ms) - 1, int(0.95 * len(ms)))]}  # fmt: skip
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    from eval.shared.chat_dev_eval import caller_turns
    from eval.shared.intake_context import _client
    from eval.shared.run_shared import load_split
    from services.chat.nlu import PROMPT_VERSION, NluClassifier

    clf = NluClassifier(_client(), channel="chat")
    jobs = [lambda ex=ex: run_example(clf, ex) for ex in EXAMPLES]
    for call in load_split("calls", "dev"):  # refuses test splits (rule 8)
        for i, (text, last) in enumerate(caller_turns(call)):
            if i < len(call["expected_intents"]):
                jobs.append(lambda c=call, i=i, t=text, q=last: run_turn(clf, c, i, t, q))
    with cf.ThreadPoolExecutor(a.workers) as pool:
        rows = list(pool.map(lambda j: j(), jobs))
    summ = summarise(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "nlu_dev.json").write_text(json.dumps(
        {"prompt": PROMPT_VERSION, "workers": a.workers, "summary": summ, "rows": rows},
        indent=1, ensure_ascii=False) + "\n", encoding="utf-8")  # fmt: skip
    print(json.dumps(summ, indent=1))
    for r in rows:
        if r.get("wrong"):
            print("WRONG", r["lang"], r["text"], "->", r["intent"], r["wrong"])
    faults = sum(r["status"] != "ok" for r in rows)
    if faults > MAX_FAULTS * len(rows):
        print(f"INVALID: {faults}/{len(rows)} calls faulted; re-run")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
