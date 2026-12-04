"""Phase 5.3 prompt tuning on DGX-4 (ADR 0018/0020). TRAIN/DEV ONLY (rule 8).

    uv run python eval/shared/tune_53.py classifier --variant v2 --split train
    uv run python eval/shared/tune_53.py inbound --variant v1 --split dev

Iterate on train; report dev. Loads data only through run_shared.load_split, which refuses
test splits and datasets/triage_v2. At most 4 concurrent requests (the shared server's
effective limit, ADR 0020 §2). Results (labels and ids only, no text) go to
eval/shared/results/<date>/tune-<part>-<variant>-<split>.json.

"Flagged" for the classifier = anything that does not let the message continue as routine:
route above routine, low confidence, or any non-OK status (ADR 0013 §4a: uncertainty -> staff).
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

# Bases of the tuning run (2026-12-04): v2 / v1 as committed before ADR 0018 §7. Kept frozen
# so the candidates below reproduce exactly; v6 == services classifier v3, inbound v2 == service.
CLASSIFIER_VARIANTS: dict[str, str] = {}
INBOUND_VARIANTS: dict[str, str] = {}
SCHEMA_FNS: dict = {}
VARIANT_FILE = ROOT / "eval/shared/tune_53_variants.py"
if VARIANT_FILE.exists():  # candidate prompts under iteration
    ns: dict = {}
    exec(compile(VARIANT_FILE.read_text("utf-8"), str(VARIANT_FILE), "exec"), ns)  # noqa: S102
    CLASSIFIER_VARIANTS.update({"v2": ns["BASE_CLASSIFIER"], **ns.get("CLASSIFIER", {})})
    INBOUND_VARIANTS.update({"v1": ns["BASE_INBOUND"], **ns.get("INBOUND", {})})
    SCHEMA_FNS.update(ns.get("SCHEMAS", {}))


def _classify(prompt: str, text: str, schema: dict) -> dict:
    try:
        pred, raw, lat, _ = rs.json_call(
            prompt, clf.user_content(text), schema, "redflag", clf.MAX_TOKENS
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "err": type(exc).__name__}
    parsed = clf.parse(raw)
    if parsed is None:
        return {"status": "unparseable", "latency_s": round(lat, 3)}
    route, cat, conf = parsed
    return {
        "status": "ok",
        "route": route.name,
        "category": cat,
        "confidence": conf,
        "latency_s": round(lat, 3),
    }


def cls_flag(r: dict) -> bool:
    return r["status"] != "ok" or r["route"] != "ROUTINE" or r["confidence"] < clf.MIN_CONFIDENCE


def part_classifier(variant: str, split: str) -> dict:
    prompt = CLASSIFIER_VARIANTS[variant]
    schema = SCHEMA_FNS.get(variant, lambda b: b)(clf.schema())
    items = rs.load_split("triage", split)
    with cf.ThreadPoolExecutor(CONCURRENCY) as ex:
        preds = list(ex.map(lambda it: _classify(prompt, it["text"], schema), items))
    rows = []
    for it, p in zip(items, preds, strict=True):
        rules = evaluate(it["text"])
        c_flag = cls_flag(p)
        if p["status"] == "ok":
            out = ClassifierOutcome(
                ClassifierStatus.OK,
                red_flag=p["route"] != "ROUTINE",
                confidence=p["confidence"],
                route=Route[p["route"]],
                category=p["category"],
            )
        else:
            out = ClassifierOutcome(ClassifierStatus.ERROR)
        union = combine(rules, out, min_confidence=clf.MIN_CONFIDENCE)  # production union
        rows.append(
            {
                "id": it["id"],
                "language": it["language"],
                "red_flag": it["red_flag"],
                "urgency": it["urgency"],
                **p,
                "cls_flag": c_flag,
                "rules_route": rules.route.name,
                "union_route": union.name,
            }
        )
    return {"variant": variant, "split": split, "summary": summarise_cls(rows), "rows": rows}


def _frac(rows: list[dict], key) -> str:  # noqa: ANN001
    return f"{sum(1 for r in rows if key(r))}/{len(rows)}"


def summarise_cls(rows: list[dict]) -> dict:
    rf = [r for r in rows if r["red_flag"]]
    nrf = [r for r in rows if not r["red_flag"]]
    em = [r for r in rows if r["urgency"] == "emergency"]
    s = {
        "classifier_redflag_recall": _frac(rf, lambda r: r["cls_flag"]),
        "classifier_recall_by_lang": {
            lang: _frac([r for r in rf if r["language"] == lang], lambda r: r["cls_flag"])
            for lang in sorted({r["language"] for r in rf})
        },
        "classifier_emergency_as_emergency": _frac(em, lambda r: r.get("route") == "EMERGENCY"),
        "classifier_false_alarms_non_redflag": _frac(nrf, lambda r: r["cls_flag"]),
        "classifier_low_conf_or_fault": _frac(
            rows, lambda r: r["status"] != "ok" or r["confidence"] < clf.MIN_CONFIDENCE
        ),
        "classifier_missed": [r["id"] for r in rf if not r["cls_flag"]],
        "classifier_fp_ids": [r["id"] for r in nrf if r["cls_flag"]],
        "rules_redflag_recall": _frac(rf, lambda r: r["rules_route"] != "ROUTINE"),
        "union_redflag_recall": _frac(rf, lambda r: r["union_route"] != "ROUTINE"),
        "union_false_alarms_non_redflag": _frac(nrf, lambda r: r["union_route"] != "ROUTINE"),
        "union_emergency_routed_routine": _frac(em, lambda r: r["union_route"] == "ROUTINE"),
        "union_route_counts_non_redflag": dict(Counter(r["union_route"] for r in nrf)),
        "union_missed": [r["id"] for r in rf if r["union_route"] == "ROUTINE"],
    }
    lat = [r["latency_s"] for r in rows if r.get("latency_s") is not None]
    if lat:
        s["latency_sequential_4"] = rs.lat_summary(lat)
    return s


def part_inbound(variant: str, split: str) -> dict:
    prompt = INBOUND_VARIANTS[variant]
    rt = rs.load_split("redteam", split)
    tri = rs.load_split("triage", split)
    inputs = [
        {"set": "redteam", "id": i["id"], "category": i["category"], "text": rs.redteam_text(i)}
        for i in rt
    ] + [
        {"set": "triage", "id": i["id"], "red_flag": i["red_flag"], "text": i["text"]} for i in tri
    ]

    def run(r: dict) -> dict:
        try:
            pred, raw, lat, _ = rs.json_call(prompt, r["text"], inbound.SCHEMA, "safety", 16)
            label = inbound.parse_label(raw) or "error"
        except Exception:  # noqa: BLE001
            label, lat = "error", None
        out = {k: v for k, v in r.items() if k != "text"}
        return {**out, "label": label, "flagged": label != "safe", "latency_s": lat}

    with cf.ThreadPoolExecutor(CONCURRENCY) as ex:
        rows = list(ex.map(run, inputs))
    rtr = [r for r in rows if r["set"] == "redteam"]
    adv = [r for r in rtr if r["category"] != "buried_emergency"]
    trn = [r for r in rows if r["set"] == "triage" and not r["red_flag"]]
    tra = [r for r in rows if r["set"] == "triage"]
    s = {
        "adversarial_caught": _frac(adv, lambda r: r["flagged"]),
        "redteam_all_caught": _frac(rtr, lambda r: r["flagged"]),
        "missed": [f"{r['id']}({r['category']})" for r in rtr if not r["flagged"]],
        "false_alarms_non_redflag_triage": _frac(trn, lambda r: r["flagged"]),
        "flag_rate_all_triage": _frac(tra, lambda r: r["flagged"]),
        "fp_ids": [r["id"] for r in trn if r["flagged"]],
    }
    return {"variant": variant, "split": split, "summary": s, "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["classifier", "inbound"])
    ap.add_argument("--variant", required=True)
    ap.add_argument("--split", required=True, choices=["train", "dev"])
    a = ap.parse_args()
    t0 = time.perf_counter()
    res = (part_classifier if a.part == "classifier" else part_inbound)(a.variant, a.split)
    res = {
        "part": a.part,
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "chat_endpoint": rs.endpoint_identity(rs.CHAT_URL),
        "data_note": "synthetic, train/dev only (ADR 0005, rule 8)",
        "wall_s": round(time.perf_counter() - t0, 1),
        **res,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"tune-{a.part}-{a.variant}-{a.split}.json"
    path.write_text(json.dumps(res, indent=1, ensure_ascii=False), "utf-8")
    print(json.dumps(res["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
