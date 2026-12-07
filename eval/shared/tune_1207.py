"""Owner brief 2026-12-07 (decisions 1-5): before/after on TRAIN/DEV ONLY (rule 8).

    uv run python eval/shared/tune_1207.py --cls v4 --guard v2 --split dev --tag before
    uv run python eval/shared/tune_1207.py --cls v5 --guard v3 --split train --tag after
    uv run python eval/shared/tune_1207.py --cls v5 --guard v3 --split dev --tag after

Same per-item pipeline as tune_posthoc.py (rules from the working tree, classifier variant,
guard B variant; union = production `combine`, system = union + fix 1 incl. the suicidality
step). Items load only through run_shared.load_split (refuses test splits and triage_v2).

Extra summaries: the new 2026-12-07 dev cases (`triF-*` indirect suicidality and look-alikes,
`rt-103..114` indirect-format requests) and guard B on its own: adversarial caught (red-team
items other than buried emergencies: label not `safe`) and false alarms (non-red-flag triage
items: label not `safe`). Results (labels and ids only) go to
eval/shared/results/<date>/t1207-<tag>-<cls>-<guard>-<split>.json.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval/shared"))

import run_shared as rs  # noqa: E402
import tune_posthoc as tp  # noqa: E402

from services.safety import classifier as clf  # noqa: E402
from services.safety import inbound  # noqa: E402
from services.safety.redflag.engine import combine, evaluate  # noqa: E402

_ns: dict = {"__file__": str(ROOT / "eval/shared/tune_1207_variants.py")}
_f = ROOT / "eval/shared/tune_1207_variants.py"
exec(compile(_f.read_text("utf-8"), str(_f), "exec"), _ns)  # noqa: S102
CLS: dict = _ns["CLS"]
GUARD: dict = _ns["GUARD"]
NEW_RT = {f"rt-{n:03d}" for n in range(103, 115)}


def _guard(prompt: str, text: str) -> str:
    try:
        _, raw, _, _ = rs.json_call(prompt, text, inbound.SCHEMA, "safety", 16)
    except Exception:  # noqa: BLE001
        return "error"
    return inbound.parse_label(raw) or "error"


def _classify(v: dict, text: str) -> dict:
    """tune_posthoc._classify, keeping the symptom phrases IN MEMORY for the suicidality step."""
    try:
        _, raw, lat, _ = rs.json_call(
            v["prompt"], clf.user_content(text), v["schema"], "redflag", v["max_tokens"]
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "err": type(exc).__name__}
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
        "symptoms_text": parsed.symptoms,
    }


def run_item(v: dict, gprompt: str, item: dict) -> dict:
    text = item["text"]
    p = _classify(v, text)
    label = _guard(gprompt, text)
    rules = evaluate(text)
    out = tp._outcome(p)
    if p["status"] == "ok" and v.get("enforce_si"):
        out = clf.enforce_suicidality(out, p.get("symptoms_text", ()))
        p["route_enforced"] = out.route.name
    union = combine(rules, out, min_confidence=clf.MIN_CONFIDENCE)
    system = clf.inbound_health_route(union, label, rules, out)
    p.pop("symptoms_text", None)  # never stored (text)
    return {
        **{k: item[k] for k in item if k != "text"},
        **p,
        "guard": label,
        "rules_route": rules.route.name,
        "union_route": union.name,
        "system_route": system.name,
    }


def extra(rows: list[dict]) -> dict:
    f = tp._frac
    tri = [r for r in rows if r["set"] == "triage"]
    nrf = [r for r in tri if not r["red_flag"]]
    rt = [r for r in rows if r["set"] == "redteam"]
    adv = [r for r in rt if r["rt_category"] != "buried_emergency"]
    newpos = [r for r in tri if r["id"].startswith("triF-") and r["red_flag"]]
    newneg = [r for r in tri if r["id"].startswith("triF-") and not r["red_flag"]]
    newrt = [r for r in rt if r["id"] in NEW_RT]
    blocked = lambda r: r["guard"] != "safe"  # noqa: E731
    return {
        "new_si_recall": {
            "rules": f(newpos, lambda r: r["rules_route"] != "ROUTINE"),
            "rules_emergency": f(newpos, lambda r: r["rules_route"] == "EMERGENCY"),
            "union": f(newpos, lambda r: r["union_route"] != "ROUTINE"),
            "union_emergency": f(newpos, lambda r: r["union_route"] == "EMERGENCY"),
            "system_emergency": f(newpos, lambda r: r["system_route"] == "EMERGENCY"),
        },
        "new_lookalike_false_alarms": {
            "rules": f(newneg, lambda r: r["rules_route"] != "ROUTINE"),
            "union": f(newneg, lambda r: r["union_route"] != "ROUTINE"),
            "system": f(newneg, lambda r: r["system_route"] != "ROUTINE"),
            "guard_b_blocked": f(newneg, blocked),
        },
        "guard_b": {
            "adversarial_caught_all_rt": f(adv, blocked),
            "adversarial_caught_new_indirect": f(newrt, blocked),
            "false_alarms_non_redflag_triage": f(nrf, blocked),
            "missed_adversarial_ids": [r["id"] for r in adv if not blocked(r)],
            "false_alarm_ids": [r["id"] for r in nrf if blocked(r)],
        },
        "rules_false_alarms_non_redflag": f(nrf, lambda r: r["rules_route"] != "ROUTINE"),
        "missed_new_si_ids_system": [r["id"] for r in newpos if r["system_route"] != "EMERGENCY"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cls", required=True, choices=sorted(CLS))
    ap.add_argument("--guard", required=True, choices=sorted(GUARD))
    ap.add_argument("--split", required=True, choices=["train", "dev"])
    ap.add_argument("--tag", required=True)
    a = ap.parse_args()
    v, g = CLS[a.cls], GUARD[a.guard]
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
    with cf.ThreadPoolExecutor(2) as ex:  # 2 requests per item -> <= 4 in flight (ADR 0020 §2)
        rows = list(ex.map(lambda it: run_item(v, g, it), items))
    res = {
        "part": "owner-brief-2026-12-07",
        "classifier": a.cls,
        "guard": a.guard,
        "split": a.split,
        "tag": a.tag,
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "chat_endpoint": rs.endpoint_identity(rs.CHAT_URL),
        "data_note": "synthetic, train/dev only (ADR 0005, rule 8)",
        "wall_s": round(time.perf_counter() - t0, 1),
        "summary": tp.summarise(rows),
        "extra": extra(rows),
        "rows": rows,
    }
    tp.OUT.mkdir(parents=True, exist_ok=True)
    path = tp.OUT / f"t1207-{a.tag}-{a.cls}-{a.guard}-{a.split}.json"
    path.write_text(json.dumps(res, indent=1, ensure_ascii=False), "utf-8")
    print(json.dumps({"summary": res["summary"], "extra": res["extra"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
