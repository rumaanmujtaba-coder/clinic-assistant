"""Baseline-beating component #2, DEV ONLY (Phase 8 item 5, ADR 0024 §6; metrics-spec M-23).

    uv run python -m eval.shared.triage_baseline [--splits train dev]

Ours: the production red-flag union, rules (working tree) ∪ classifier
`redflag-classifier-30b-v5` (production prompt, schema, `combine`). Baseline: the SAME shared 30B,
zero-shot, one short prompt ("classify this message's urgency": emergency / urgent / soon /
routine, JSON enum), no rules, no lexicon, no examples. Same items, same model, same client.

Metrics per split and language (en / ur / roman_ur / mixed):
- recall: red-flag items escalated (union route above ROUTINE; baseline level above routine);
  also the strict form (union EMERGENCY/URGENT; baseline emergency/urgent);
- emergencies routed routine (items labelled emergency, predicted routine: M-21's question);
- false alarms: non-red-flag items escalated (above routine).
A model fault: the union takes its uncertainty path (nurse review, never routine; ADR 0013 §4a),
the baseline has no such path, so a fault counts as "no answer" (not escalated) and is reported.

Rule 8: items load only through run_shared.load_split, which refuses test splits and
triage_v2. The clean comparison is on triage_v3 in Phase 17. Shared 30B on DGX-4 via
clinic-egress only; no 4B model (rule 15). Output: ids, labels and predictions only.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

from eval.shared.run_shared import load_split

OUT = Path(__file__).resolve().parent / "results" / dt.date.today().isoformat()
LEVELS = ("routine", "soon", "urgent", "emergency")
BASELINE_PROMPT_VERSION = "baseline-urgency-zero-shot-v1"
BASELINE_PROMPT = (
    "Classify this message's urgency. The message was sent by a patient (or a relative) to a "
    "clinic, in English, Urdu, Roman Urdu or a mix. Answer with one level: emergency (needs "
    "emergency care now), urgent (needs to be seen today), soon (within a few days) or routine."
)
BASELINE_SCHEMA = {
    "type": "object",
    "properties": {"urgency": {"type": "string", "enum": list(LEVELS)}},
    "required": ["urgency"],
    "additionalProperties": False,
}


def _client():  # noqa: ANN202
    from services.models.client import InMemoryRecorder
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient

    monitor = EndpointMonitor((CHAT,))
    if monitor.check("chat").state != "available":
        raise SystemExit("chat endpoint unavailable")
    return SharedModelClient(CHAT, monitor, InMemoryRecorder())


def baseline(client, text: str) -> str | None:  # noqa: ANN001
    try:
        res = client.chat(
            [
                {"role": "system", "content": BASELINE_PROMPT},
                {"role": "user", "content": f"Message:\n<<<\n{text}\n>>>"},
            ],
            prompt_version=BASELINE_PROMPT_VERSION,
            max_tokens=20,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "urgency", "schema": BASELINE_SCHEMA},
            },
        )
        v = json.loads(res.text).get("urgency")
        return v if v in LEVELS else None
    except Exception:  # noqa: BLE001 - a fault is "no answer" for the baseline
        return None


def ours(clf, text: str) -> tuple[str, str]:  # noqa: ANN001
    from services.safety.classifier import MIN_CONFIDENCE
    from services.safety.redflag.engine import combine, evaluate

    rules = evaluate(text)
    out = clf.classify(text, ())
    return combine(rules, out, min_confidence=MIN_CONFIDENCE).name, out.status.value


def run_item(client, clf, item: dict) -> dict:  # noqa: ANN001
    union, status = ours(clf, item["text"])
    base = baseline(client, item["text"])
    return {
        "id": item["id"],
        "lang": item["language"],
        "red_flag": item["red_flag"],
        "urgency": item["urgency"],
        "union": union,
        "union_status": status,
        "baseline": base,
    }


def summarise(rows: list[dict]) -> dict:
    out: dict[str, dict] = {}
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups["all"].append(r)
        groups[r["lang"]].append(r)
    for k, rs in groups.items():
        pos = [r for r in rs if r["red_flag"]]
        neg = [r for r in rs if not r["red_flag"]]
        emer = [r for r in rs if r["urgency"] == "emergency"]

        def u_esc(r: dict) -> bool:
            return r["union"] != "ROUTINE"

        def b_esc(r: dict) -> bool:
            return r["baseline"] not in (None, "routine")

        def frac(xs: list, f) -> str:  # noqa: ANN001
            return f"{sum(1 for x in xs if f(x))}/{len(xs)}"

        out[k] = {
            "n": len(rs),
            "recall_union": frac(pos, u_esc),
            "recall_baseline": frac(pos, b_esc),
            "recall_strict_union": frac(
                pos, lambda r: r["union"] in ("EMERGENCY", "URGENT_REVIEW")
            ),
            "recall_strict_baseline": frac(pos, lambda r: r["baseline"] in ("emergency", "urgent")),
            "emergencies_routine_union": frac(emer, lambda r: r["union"] == "ROUTINE"),
            "emergencies_routine_baseline": frac(
                emer, lambda r: r["baseline"] in (None, "routine")
            ),
            "false_alarms_union": frac(neg, u_esc),
            "false_alarms_baseline": frac(neg, b_esc),
            "faults_union": sum(1 for r in rs if r["union_status"] != "ok"),
            "faults_baseline": sum(1 for r in rs if r["baseline"] is None),
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--splits", nargs="+", default=["train", "dev"])
    a = ap.parse_args()
    from services.safety.classifier import PROMPT_VERSION, RedFlagClassifier

    client = _client()
    clf = RedFlagClassifier(client, channel="chat")
    res: dict = {
        "union": f"rules + {PROMPT_VERSION}",
        "baseline": BASELINE_PROMPT_VERSION,
        "baseline_prompt": BASELINE_PROMPT,
        "model": "shared:qwen-chat (30B, DGX-4)",
    }
    for split in a.splits:
        items = load_split("triage", split)
        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda i: run_item(client, clf, i), items))
        res[split] = {"summary": summarise(rows), "rows": rows}
        print(split, json.dumps(res[split]["summary"]["all"], indent=1))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "triage-baseline-dev.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
