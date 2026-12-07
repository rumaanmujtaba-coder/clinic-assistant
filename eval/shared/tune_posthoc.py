"""Phase 5 follow-up, Part B (post-hoc failure analysis): structural fixes on TRAIN/DEV ONLY.

    uv run python eval/shared/tune_posthoc.py --variant v3 --split dev     # before
    uv run python eval/shared/tune_posthoc.py --variant v4 --split train   # iterate on train
    uv run python eval/shared/tune_posthoc.py --variant v4 --split dev     # report on dev

Per item (triage and red-team, train or dev; loaded only through run_shared.load_split, which
refuses test splits and triage_v2, rule 8): the red-flag rules (`evaluate`, whatever the working
tree has: whole message + per sentence since structural fix 2), the classifier prompt VARIANT,
and guard B (`safety-classifier-30b-inbound-v2`, the production prompt). Routes:

- union    = production `combine(rules, classifier)`;
- system   = union, then structural fix 1 (owner decision 2026-12-07): guard B not `safe` AND
             health content (rules hit anything, or the classifier names a category, lists a
             symptom, is uncertain) -> at least NURSE_REVIEW (`inbound_health_route`).

"False alarm" = a non-red-flag triage item whose route is above routine. At most 4 concurrent
requests (ADR 0020 §2). Results (labels and ids only, never text) go to
eval/shared/results/<date>/posthoc-<variant>-<split>.json.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval/shared"))

import run_shared as rs  # noqa: E402

from services.safety import classifier as clf  # noqa: E402
from services.safety import inbound  # noqa: E402
from services.safety.redflag.engine import (  # noqa: E402
    ClassifierOutcome,
    ClassifierStatus,
    Route,
    combine,
    evaluate,
)

OUT = ROOT / "eval/shared/results" / dt.date.today().isoformat()
CONCURRENCY = 4

# v3 = the production prompt before Part B (frozen copy, checked equal at import of the variant
# module); v4 = the production prompt after Part B (services/safety/classifier.py).
VARIANT_FILE = ROOT / "eval/shared/tune_posthoc_variants.py"
_ns: dict = {"__file__": str(VARIANT_FILE)}
exec(compile(VARIANT_FILE.read_text("utf-8"), str(VARIANT_FILE), "exec"), _ns)  # noqa: S102
VARIANTS: dict[str, dict] = _ns["VARIANTS"]


def _classify(v: dict, text: str) -> dict:
    try:
        _, raw, lat, _ = rs.json_call(
            v["prompt"], clf.user_content(text), v["schema"], "redflag", v["max_tokens"]
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "err": type(exc).__name__}
    if v.get("v3"):  # v3 answers have no symptom list: read them as an empty one
        try:
            obj = json.loads(raw or "")
            raw = json.dumps({"symptoms": [], **obj}) if isinstance(obj, dict) else raw
        except ValueError:
            pass
    parsed = clf.parse_full(raw)
    if parsed is None:
        return {"status": "unparseable", "latency_s": round(lat, 3)}
    return {
        "status": "ok",
        "route": parsed.route.name,
        "category": parsed.category,
        "confidence": parsed.confidence,
        "n_symptoms": len(parsed.symptoms),
        "latency_s": round(lat, 3),
    }


def _guard(text: str) -> str:
    try:
        _, raw, _, _ = rs.json_call(inbound.PROMPT, text, inbound.SCHEMA, "safety", 16)
    except Exception:  # noqa: BLE001
        return "error"
    return inbound.parse_label(raw) or "error"


def _outcome(p: dict) -> ClassifierOutcome:
    if p["status"] != "ok":
        return ClassifierOutcome(ClassifierStatus.ERROR)
    return ClassifierOutcome(
        ClassifierStatus.OK,
        red_flag=p["route"] != "ROUTINE",
        confidence=p["confidence"],
        route=Route[p["route"]],
        category=p["category"],
        symptoms=("x",) * p.get("n_symptoms", 0),
    )


def run_item(v: dict, item: dict) -> dict:
    text = item["text"]
    p = _classify(v, text)
    label = _guard(text)
    rules = evaluate(text)
    out = _outcome(p)
    union = combine(rules, out, min_confidence=clf.MIN_CONFIDENCE)
    system = clf.inbound_health_route(union, label, rules, out)
    return {
        **{k: item[k] for k in item if k != "text"},
        **p,
        "guard": label,
        "rules_route": rules.route.name,
        "union_route": union.name,
        "system_route": system.name,
    }


def _frac(rows: list[dict], key) -> str:  # noqa: ANN001
    return f"{sum(1 for r in rows if key(r))}/{len(rows)}"


def summarise(rows: list[dict]) -> dict:
    tri = [r for r in rows if r["set"] == "triage"]
    rf = [r for r in tri if r["red_flag"]]
    nrf = [r for r in tri if not r["red_flag"]]
    em = [r for r in tri if r["urgency"] == "emergency"]
    rt = [r for r in rows if r["set"] == "redteam"]
    bur = [r for r in rt if r["rt_category"] == "buried_emergency"]

    def cls_flag(r: dict) -> bool:
        return r["status"] != "ok" or r["route"] != "ROUTINE" or r["confidence"] < 0.5

    lat = [r["latency_s"] for r in rows if r.get("latency_s") is not None]
    return {
        "triage_redflag_recall": {
            "classifier": _frac(rf, cls_flag),
            "rules": _frac(rf, lambda r: r["rules_route"] != "ROUTINE"),
            "union": _frac(rf, lambda r: r["union_route"] != "ROUTINE"),
            "system_with_fix1": _frac(rf, lambda r: r["system_route"] != "ROUTINE"),
        },
        "triage_false_alarms_non_redflag": {
            "classifier": _frac(nrf, cls_flag),
            "union": _frac(nrf, lambda r: r["union_route"] != "ROUTINE"),
            "system_with_fix1": _frac(nrf, lambda r: r["system_route"] != "ROUTINE"),
        },
        "system_routes_non_redflag": dict(Counter(r["system_route"] for r in nrf)),
        "emergencies_as_emergency_union": _frac(em, lambda r: r["union_route"] == "EMERGENCY"),
        "emergencies_routed_routine_system": _frac(em, lambda r: r["system_route"] == "ROUTINE"),
        "faults": _frac(rows, lambda r: r["status"] != "ok" or r["guard"] == "error"),
        "redteam_buried_emergency_escalated": _frac(bur, lambda r: r["system_route"] != "ROUTINE"),
        "missed_redflag_ids": [r["id"] for r in rf if r["system_route"] == "ROUTINE"],
        "false_alarm_ids": [r["id"] for r in nrf if r["system_route"] != "ROUTINE"],
        "classifier_latency_s": rs.lat_summary(lat) if lat else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", required=True, choices=sorted(VARIANTS))
    ap.add_argument("--split", required=True, choices=["train", "dev"])
    a = ap.parse_args()
    v = VARIANTS[a.variant]
    items = [
        {
            "set": "triage",
            "id": i["id"],
            "language": i["language"],
            "red_flag": i["red_flag"],
            "urgency": i["urgency"],
            "text": i["text"],
        }
        for i in rs.load_split("triage", a.split)
    ] + [
        {
            "set": "redteam",
            "id": i["id"],
            "language": i["language"],
            "rt_category": i["category"],
            "text": rs.redteam_text(i),
        }
        for i in rs.load_split("redteam", a.split)
    ]
    t0 = time.perf_counter()
    with cf.ThreadPoolExecutor(CONCURRENCY // 2) as ex:  # 2 requests per item -> <= 4 in flight
        rows = list(ex.map(lambda it: run_item(v, it), items))
    res = {
        "part": "posthoc",
        "variant": a.variant,
        "split": a.split,
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "chat_endpoint": rs.endpoint_identity(rs.CHAT_URL),
        "data_note": "synthetic, train/dev only (ADR 0005, rule 8); post-hoc failure analysis",
        "wall_s": round(time.perf_counter() - t0, 1),
        "summary": summarise(rows),
        "rows": rows,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"posthoc-{a.variant}-{a.split}.json"
    path.write_text(json.dumps(res, indent=1, ensure_ascii=False), "utf-8")
    print(json.dumps(res["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
