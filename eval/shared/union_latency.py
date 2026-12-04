"""Added latency of the full red-flag union + inbound guard B (Phase 5.3, ADR 0018). DEV ONLY.

    uv run python eval/shared/union_latency.py

Per message: rules (`evaluate`), the red-flag classifier (`redflag-classifier-30b-v3`) and the
inbound guard B (`safety-classifier-30b-inbound-v2`), through the PRODUCTION wrappers
(`UnionRedFlag`, `InboundSafetyCheck`) over `SharedModelClient` with its production defaults
(timeout 2 s, 1 retry, 5 s deadline, breaker), via clinic-egress to DGX-4.

There is no turn orchestrator yet (Phase 6), so both orderings are measured:
  parallel   classifier and guard B started together; added latency = rules + max(both)
  sequential guard B then classifier; added latency = rules + sum
at 1 and 10 concurrent messages. The shared server runs at most 4 requests at a time
(ADR 0020 §2); each message costs 2 requests, so 10 concurrent messages = 20 requests
competing for 4 slots. Text from triage dev only (rule 8); results hold numbers and statuses.
"""

from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval/shared"))

import run_shared as rs  # noqa: E402

from services.models.client import InMemoryRecorder  # noqa: E402
from services.models.shared import CHAT, EndpointMonitor, SharedModelClient  # noqa: E402
from services.safety import classifier as clf  # noqa: E402
from services.safety import inbound  # noqa: E402
from services.safety.redflag.engine import evaluate  # noqa: E402

OUT = ROOT / "eval/shared/results" / dt.date.today().isoformat()


def pct(xs: list[float], q: float) -> float:
    return rs.pct(xs, q)


def summary(xs: list[float]) -> dict:
    return {
        "n": len(xs),
        "p50_s": round(statistics.median(xs), 3),
        "p95_s": round(pct(xs, 0.95), 3),
        "max_s": round(max(xs), 3),
    }


def main() -> None:
    monitor = EndpointMonitor((CHAT,))
    if monitor.check("chat").state != "available":
        raise SystemExit("chat endpoint unavailable")
    client = SharedModelClient(CHAT, monitor, InMemoryRecorder())  # production defaults
    union = clf.UnionRedFlag(clf.RedFlagClassifier(client))
    guard = inbound.InboundSafetyCheck(client)
    texts = [it["text"] for it in rs.load_split("triage", "dev")]

    def one(text: str, mode: str) -> dict:
        t0 = time.perf_counter()
        evaluate(text)
        t_rules = time.perf_counter() - t0
        if mode == "parallel":
            with cf.ThreadPoolExecutor(2) as ex:
                fu = ex.submit(union.assess, text)
                fg = ex.submit(guard.check, text)
                u, g = fu.result(), fg.result()
        else:
            g = guard.check(text)
            u = union.assess(text)
        return {
            "total_s": time.perf_counter() - t0,
            "rules_s": t_rules,
            "classifier_status": u.classifier.status.value,
            "guard_label": g.label,
            "guard_reason": g.reason,
        }

    results = {}
    t_all = time.perf_counter()
    for mode in ("parallel", "sequential"):
        for conc, n in ((1, 30), (10, 40)):
            batch = texts[:n]
            t0 = time.perf_counter()
            with cf.ThreadPoolExecutor(conc) as ex:
                rows = list(ex.map(lambda t: one(t, mode), batch))  # noqa: B023
            wall = time.perf_counter() - t0
            results[f"{mode}_c{conc}"] = {
                "concurrent_messages": conc,
                "messages": n,
                "burst_s": round(wall, 1),
                "added_latency": summary([r["total_s"] for r in rows]),
                "rules_ms_max": round(1000 * max(r["rules_s"] for r in rows), 2),
                "classifier_status": dict(Counter(r["classifier_status"] for r in rows)),
                "guard_outcome": dict(
                    Counter(f"{r['guard_label']}/{r['guard_reason']}" for r in rows)
                ),
            }
            print(mode, conc, json.dumps(results[f"{mode}_c{conc}"]), flush=True)
            time.sleep(2)
    res = {
        "part": "union-latency",
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "chat_endpoint": rs.endpoint_identity(rs.CHAT_URL),
        "prompt_versions": [clf.PROMPT_VERSION, inbound.PROMPT_VERSION],
        "client": "SharedModelClient production defaults (timeout 2 s, 1 retry, 5 s deadline)",
        "server_limit_note": "shared server runs at most 4 requests at once (ADR 0020 §2)",
        "data_note": "synthetic triage dev texts only (rule 8)",
        "wall_s": round(time.perf_counter() - t_all, 1),
        "results": results,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "union-latency.json").write_text(json.dumps(res, indent=1), "utf-8")


if __name__ == "__main__":
    main()
