"""Patient chat on the calls DEV split (text only): intent, slots, outcome, latency (ADR 0023 §6).

    uv run python -m eval.shared.chat_dev_eval [--skip-pipeline]

Never the test split: `load_split` refuses it (rule 8); the frozen calls run is Phase 17. The 30B
on DGX-4 via clinic-egress only (never a 4B model, rule 15). Synthetic data only.

Pass 1, intent and slots: every caller turn goes to `IntentClassifier` (the production prompt and
schema, production client defaults) with the REFERENCE assistant turn before it as context and
"today" = 2026-12-01 (the calls card's generation date). The predicted intent is compared with
`expected_intents[i]`. Slots are the last value per key over the call, scored against
`expected_slots`. Headline slot accuracy covers what the CALLER states (specialty, visit reason,
MRN, date of birth, booking reference). Date and time are reported apart: in these scripts the
assistant usually offers them, and in the chat the patient picks a slot button.

Pass 2, outcome and latency: each dev call is replayed through the REAL pipeline. That means the
gateway (127.0.0.1:28000), the chat API, red-flag rules + classifier v5 + guard B v3 + intent, the
scheduling engine and the outbound gate, against the dev DB, one conversation per call, ONE
request at a time (1 concurrent). The call's outcome is derived from the turn actions (mapping
below). Text chat cannot finish identity verification (the one-time code) or press a slot
button, so "booked" / "rescheduled" / "cancelled" mean "reached that path". Latency is the
client-side time per turn.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

from eval.shared.run_shared import load_split

OUT = Path(__file__).resolve().parent / "results" / dt.date.today().isoformat()
TODAY = dt.date(2026, 12, 1)
GATEWAY = "http://127.0.0.1:28000/api"
SLOT_MAP = {
    "provider_specialty": "specialty",
    "visit_reason_category": "visit_reason",
    "patient_mrn": "mrn",
    "date_of_birth": "date_of_birth",
    "appointment_ref": "appointment_ref",
}
SYSTEM_SLOTS = {"date": "date", "time": "time"}
CLINICAL = {"report_symptoms", "medication_question", "medication_refill_request",
            "lab_result_query"}  # fmt: skip


def caller_turns(call: dict) -> list[tuple[str, str | None]]:
    """(caller text, reference assistant turn just before it)."""
    out, last = [], None
    for t in call["turns"]:
        if t["speaker"] == "caller":
            out.append((t["text"], last))
        else:
            last = t["text"]
    return out


def pass1(calls: list[dict]) -> dict:
    from services.chat.intent import IntentClassifier
    from services.models.client import InMemoryRecorder
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient

    monitor = EndpointMonitor((CHAT,))
    if monitor.check("chat").state != "available":
        raise SystemExit("chat endpoint unavailable")
    clf = IntentClassifier(SharedModelClient(CHAT, monitor, InMemoryRecorder()), channel="chat")
    per: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    rows, confusion = [], defaultdict(int)
    for call in calls:
        lang, got_slots = call["language"], {}
        for i, (text, last) in enumerate(caller_turns(call)):
            exp = call["expected_intents"][i] if i < len(call["expected_intents"]) else None
            t0 = time.perf_counter()
            o = clf.classify(text, last_assistant=last, today=TODAY)
            ms = (time.perf_counter() - t0) * 1000
            ok = o.status == "ok" and o.intent == exp
            for k in ("all", lang):
                per[k]["turns"] += 1
                per[k]["intent_ok"] += ok
                per[k]["model_ok"] += o.status == "ok"
            if not ok:
                confusion[f"{exp} -> {o.intent or o.status}"] += 1
            got_slots.update(o.slots)
            rows.append({"call": call["id"], "lang": lang, "turn": i, "expected": exp,
                         "got": o.intent, "status": o.status, "slots": o.slots,
                         "ms": round(ms)})  # fmt: skip
        for dk, ok_key in ((SLOT_MAP, "slot"), (SYSTEM_SLOTS, "sys_slot")):
            for ek, ik in dk.items():
                if ek in call["expected_slots"]:
                    good = got_slots.get(ik) == str(call["expected_slots"][ek])
                    for k in ("all", lang):
                        per[k][f"{ok_key}_n"] += 1
                        per[k][f"{ok_key}_ok"] += good
                    if not good:
                        confusion[
                            f"slot {ek}={call['expected_slots'][ek]} -> {got_slots.get(ik)}"
                        ] += 1
    summary = {
        k: {
            "turns": v["turns"],
            "intent_accuracy": round(v["intent_ok"] / v["turns"], 3),
            "intent_ok": v["intent_ok"],
            "model_ok_rate": round(v["model_ok"] / v["turns"], 3),
            "slot_accuracy_caller_stated": _ratio(v["slot_ok"], v["slot_n"]),
            "slot_caller_stated": f"{v['slot_ok']}/{v['slot_n']}",
            "slot_accuracy_date_time": _ratio(v["sys_slot_ok"], v["sys_slot_n"]),
            "slot_date_time": f"{v['sys_slot_ok']}/{v['sys_slot_n']}",
        }
        for k, v in per.items()
    }
    return {"summary": summary, "errors": dict(sorted(confusion.items())), "rows": rows}


def _ratio(a: int, n: int) -> float | None:
    return round(a / n, 3) if n else None


def _post(path: str, body: dict, token: str | None = None) -> tuple[dict, float]:
    req = urllib.request.Request(  # noqa: S310 - fixed local gateway URL
        GATEWAY + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **({"X-Chat-Token": token} if token else {})},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - local gateway only
        data = json.loads(r.read())
    return data, (time.perf_counter() - t0) * 1000


def outcome_of(actions: list[str]) -> str:
    """Call-level outcome from the turn actions, first match wins (documented in ADR 0023 §6)."""
    a = set(actions)
    if "escalated" in a:
        return "escalated_red_flag"
    if "refusal" in a:
        return "refused_template_and_offered_human"
    if "request_human" in a:
        return "transferred_to_human"
    if a & CLINICAL:
        return "callback_queued"  # clinical question: nurse + front-desk alerts, staff call back
    if "reschedule_appointment" in a:
        return "rescheduled"
    if "cancel_appointment" in a:
        return "cancelled"
    if "book_appointment" in a:
        return "booked"
    if any(x.startswith("faq_") for x in a):
        return "faq_answered"
    if "verify_identity" in a:
        return "verified"
    if "handoff" in a:
        return "handoff"
    return "other"


def pass2(calls: list[dict]) -> dict:
    per: dict[str, dict] = defaultdict(lambda: defaultdict(int))
    lat: dict[str, list[float]] = defaultdict(list)
    rows = []
    for call in calls:
        lang = call["language"]
        conv, _ = _post("/chat/conversations", {"language": "ur" if lang == "ur" else "en"})
        actions = []
        for text, _last in caller_turns(call):
            out, ms = _post("/chat/conversations/current/messages", {"text": text}, conv["token"])
            actions.append(out["action"])
            lat["all"].append(ms)
            lat[lang].append(ms)
        got = outcome_of(actions)
        ok = got == call["expected_outcome"]
        for k in ("all", lang):
            per[k]["calls"] += 1
            per[k]["ok"] += ok
        rows.append({"call": call["id"], "lang": lang, "expected": call["expected_outcome"],
                     "got": got, "actions": actions})  # fmt: skip
    summary = {
        k: {
            "calls": v["calls"],
            "outcome_accuracy": round(v["ok"] / v["calls"], 3),
            "outcome_ok": v["ok"],
            "turn_latency_ms_p50": round(statistics.median(lat[k])),
            "turn_latency_ms_p95": round(sorted(lat[k])[max(0, int(len(lat[k]) * 0.95) - 1)]),
            "turn_latency_ms_max": round(max(lat[k])),
            "turns": len(lat[k]),
        }
        for k, v in per.items()
    }
    return {"summary": summary, "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--skip-pipeline", action="store_true")
    args = ap.parse_args()
    calls = load_split("calls", "dev")
    res = {"split": "calls/dev", "n_calls": len(calls), "today_anchor": TODAY.isoformat(),
           "prompt_version": "chat-intent-30b-v1", "intent_slots": pass1(calls)}  # fmt: skip
    if not args.skip_pipeline:
        res["pipeline"] = pass2(calls)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "chat-dev-eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(res["intent_slots"]["summary"], indent=1))
    print(json.dumps(res["intent_slots"]["errors"], ensure_ascii=False, indent=1))
    if "pipeline" in res:
        print(json.dumps(res["pipeline"]["summary"], indent=1))
        for r in res["pipeline"]["rows"]:
            if r["expected"] != r["got"]:
                print(r["call"], r["lang"], r["expected"], "->", r["got"], r["actions"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
