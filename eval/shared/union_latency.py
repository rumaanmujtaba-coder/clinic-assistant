"""Added latency of the full red-flag union + inbound guard B (Phase 5.3, ADR 0018). DEV ONLY.

    uv run python eval/shared/union_latency.py

Per message: rules (`evaluate`), the red-flag classifier (`redflag-classifier-30b-v3`) and the
inbound guard B (`safety-classifier-30b-inbound-v2`), through the PRODUCTION wrappers
(`UnionRedFlag`, `InboundSafetyCheck`) over `SharedModelClient` with its production defaults
(timeout 2 s, 1 retry, 5 s deadline, breaker), via clinic-egress to DGX-4.

2026-12-04 (first run, ADR 0018 §7.3, `union-latency.json`): both orderings without a client
limiter. Second run (ADR 0020 §8, `union-latency-limiter.json`): parallel ordering through the
client-side limiter (H18-C5), per channel, at 1, 10 and 20 concurrent messages. The shared
server runs at most 4 requests at a time (ADR 0020 §2); each message costs 2 requests, so 10
concurrent messages = 20 requests competing for 4 slots. Text from triage dev only (rule 8);
results hold numbers and statuses.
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
    """Through the client-side limiter (H18-C5, ADR 0020 §8): both calls are `safety` priority,
    with the channel's queue-wait limit. Parallel ordering (classifier ‖ guard B). Measured per
    channel (chat vs voice limits) at 1, 10 and 20 concurrent messages. A message FAILS when
    either check did not return a usable answer (classifier status not ok, guard B not a label):
    it then took the fail-safe path (hand-off + staff alert), never a silent pass."""
    from services.models.limiter import limiter_for

    monitor = EndpointMonitor((CHAT,))
    if monitor.check("chat").state != "available":
        raise SystemExit("chat endpoint unavailable")
    recorder = InMemoryRecorder()
    client = SharedModelClient(CHAT, monitor, recorder)  # production defaults
    limiter = limiter_for("chat")
    texts = [it["text"] for it in rs.load_split("triage", "dev")]
    texts = (texts * 2)[:80]  # dev has 161 since 2026-12-07; levels use at most 80

    def one(text: str, channel: str) -> dict:
        union = clf.UnionRedFlag(clf.RedFlagClassifier(client, channel=channel))
        guard = inbound.InboundSafetyCheck(client, channel=channel)
        t0 = time.perf_counter()
        evaluate(text)
        t_rules = time.perf_counter() - t0
        with cf.ThreadPoolExecutor(2) as ex:
            fu = ex.submit(union.assess, text)
            fg = ex.submit(guard.check, text)
            u, g = fu.result(), fg.result()
        st = u.classifier.status.value
        return {
            "total_s": time.perf_counter() - t0,
            "rules_s": t_rules,
            "classifier_status": st,
            "guard_label": g.label,
            "guard_reason": g.reason,
            "failed": st != "ok" or g.reason != "ok",
        }

    results = {}
    t_all = time.perf_counter()
    levels = (
        (("chat", 1, 40), ("voice", 1, 40), ("chat", 10, 80), ("voice", 10, 80))
        if "--owner-1207" in sys.argv  # owner brief 2026-12-07: 1 and 10 concurrent, v5 + B v3
        else (("chat", 1, 20), ("chat", 10, 40), ("voice", 10, 40), ("chat", 20, 40),
              ("voice", 20, 40))
    )  # fmt: skip
    for channel, conc, n in levels:
        batch = texts[:n]
        limiter.peak_in_flight = 0
        n_rec = len(recorder.rows)
        t0 = time.perf_counter()
        with cf.ThreadPoolExecutor(conc) as ex:
            rows = list(ex.map(lambda t: one(t, channel), batch))  # noqa: B023
        wall = time.perf_counter() - t0
        ok = [r["total_s"] for r in rows if not r["failed"]]
        recs = recorder.rows[n_rec:]
        cls_recs = [r for r in recs if r.prompt_version == clf.PROMPT_VERSION]
        key = f"{channel}_c{conc}"
        results[key] = {
            "channel": channel,
            "concurrent_messages": conc,
            "messages": n,
            "burst_s": round(wall, 1),
            "added_latency_all": summary([r["total_s"] for r in rows]),
            "added_latency_answered": summary(ok) if ok else None,
            "failed_messages": sum(r["failed"] for r in rows),
            "failure_rate": round(sum(r["failed"] for r in rows) / n, 3),
            "client_peak_in_flight": limiter.peak_in_flight,
            "call_outcomes": dict(Counter(r.outcome for r in recorder.rows[n_rec:])),
            # Classifier calls that needed a retry or timed out on every attempt (2026-12-07).
            "classifier_first_attempt_timeouts": sum(
                1 for r in cls_recs if r.attempts > 1 or r.outcome == "timeout"
            ),
            "classifier_calls": len(cls_recs),
            "classifier_fallback_rate": round(
                sum(1 for r in rows if r["classifier_status"] != "ok") / n, 3
            ),
            "rules_ms_max": round(1000 * max(r["rules_s"] for r in rows), 2),
            "classifier_status": dict(Counter(r["classifier_status"] for r in rows)),
            "guard_outcome": dict(Counter(f"{r['guard_label']}/{r['guard_reason']}" for r in rows)),
        }
        print(key, json.dumps(results[key]), flush=True)
        time.sleep(2)
    cfg = limiter.config
    res = {
        "part": "union-latency-limiter",
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "chat_endpoint": rs.endpoint_identity(rs.CHAT_URL),
        "prompt_versions": [clf.PROMPT_VERSION, inbound.PROMPT_VERSION],
        "client": "SharedModelClient production defaults (timeout 2 s, 1 retry, 5 s deadline)"
        " + client-side limiter (H18-C5); safety calls: chat 4 s / voice 2 s per attempt"
        " (owner 2026-12-07)",
        "limiter": {
            "max_in_flight": cfg.max_in_flight,
            "max_queue": cfg.max_queue,
            "safety_wait_chat_s": cfg.safety_wait_chat_s,
            "safety_wait_voice_s": cfg.safety_wait_voice_s,
            "other_wait_s": cfg.other_wait_s,
        },
        "ordering": "parallel (classifier ‖ guard B), both priority safety",
        "server_limit_note": "shared server runs at most 4 requests at once (ADR 0020 §2)",
        "data_note": "synthetic triage dev texts only (rule 8)",
        "wall_s": round(time.perf_counter() - t_all, 1),
        "results": results,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    name = "union-latency-1207.json" if "--owner-1207" in sys.argv else "union-latency-limiter.json"
    res["limiter"]["safety_timeout_chat_s"] = cfg.safety_timeout_chat_s
    (OUT / name).write_text(json.dumps(res, indent=1), "utf-8")


if __name__ == "__main__":
    main()
