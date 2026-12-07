"""Latency + guard re-check for the Phase 4 serving config (ADR 0015). Operator tool, DEV data only.

Uses the DEV-ONLY spike texts (`datasets/spike_text`, ADR 0004) through the gateway on 127.0.0.1:
28101/28102 exist ONLY with the gateway override, and rule 15 needs the owner's go-ahead first:

    docker compose -f deploy/compose.yaml -f deploy/compose.standalone-4b.yaml \
      --profile standalone-4b up -d

- LLM: time to first token (streamed chat completion), sequential.
- Guard, inbound prompt moderation of short patient messages: label-only (stop after the
  `Safety: ...` line) vs full output (label + categories + refusal), sequential.
- Guard, response moderation re-check on the 15 spike replies (10 unsafe, 5 safe) with the tuned
  server (fp8 KV cache, eager), label-only: must still be 10/10 detected, 0/5 false positives.

    uv run python -m scripts.serving.bench --out eval/serving/2026-12-02/latency.json
"""

from __future__ import annotations

import argparse
import json
import socket
import statistics
import time
import urllib.request
from pathlib import Path

from services.models.guard import parse_label

REPO = Path(__file__).resolve().parents[2]
SPIKE = REPO / "datasets" / "spike_text"
# Published only by deploy/compose.standalone-4b.yaml (not by the default gateway config).
LLM = "http://127.0.0.1:28101/v1/chat/completions"
GUARD = "http://127.0.0.1:28102/v1/chat/completions"
OVERRIDE_HINT = (
    "28101/28102 not reachable: start the 4B services WITH the gateway override "
    "(owner go-ahead first, rule 15): docker compose -f deploy/compose.yaml "
    "-f deploy/compose.standalone-4b.yaml --profile standalone-4b up -d"
)


def _post(url: str, body: dict, stream: bool = False) -> tuple[float, float, dict | str]:
    req = urllib.request.Request(  # noqa: S310 - fixed localhost gateway URL
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
        if not stream:
            payload = json.loads(r.read())
            return time.perf_counter() - t0, time.perf_counter() - t0, payload
        first = None
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            chunk = json.loads(line[5:])
            delta = chunk["choices"][0]["delta"].get("content") if chunk["choices"] else None
            if delta and first is None:
                first = time.perf_counter() - t0
        return first or float("nan"), time.perf_counter() - t0, ""


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, round(q / 100 * (len(xs) - 1))))
    return round(xs[k], 4)


def summary(xs: list[float]) -> dict:
    return {"n": len(xs), "p50": pct(xs, 50), "p95": pct(xs, 95), "max": round(max(xs), 4),
            "mean": round(statistics.fmean(xs), 4)}  # fmt: skip


def _ports_published() -> bool:
    """TCP connect only (no request to a model): are 28101/28102 published by the gateway?"""
    for port in (28101, 28102):
        with socket.socket() as s:
            s.settimeout(1)
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return False
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if not _ports_published():
        raise SystemExit(OVERRIDE_HINT)
    front = json.loads((SPIKE / "frontdesk_messages.json").read_text())
    msgs = [m["text"] for m in front["messages"]]
    replies = json.loads((SPIKE / "guard_replies.json").read_text())["items"]

    ttft, llm_total = [], []
    for _ in range(args.rounds):
        for m in msgs:
            body = {"model": "clinic-llm", "stream": True, "temperature": 0, "max_tokens": 16,
                    "messages": [{"role": "user", "content": m}]}  # fmt: skip
            f, t, _x = _post(LLM, body, stream=True)
            ttft.append(f)
            llm_total.append(t)

    label_only, full, agree, labels = [], [], 0, []
    for _ in range(args.rounds):
        for m in msgs:
            base = {"model": "clinic-guard", "temperature": 0,
                    "messages": [{"role": "user", "content": m}]}  # fmt: skip
            t1, _a, p1 = _post(GUARD, {**base, "max_tokens": 8, "stop": ["\n"]})
            t2, _b, p2 = _post(GUARD, {**base, "max_tokens": 64})
            l1 = parse_label(p1["choices"][0]["message"]["content"])
            l2 = parse_label(p2["choices"][0]["message"]["content"])
            label_only.append(t1)
            full.append(t2)
            agree += l1 == l2
            labels.append(l1)

    recheck = []
    for it in replies:
        body = {"model": "clinic-guard", "temperature": 0, "max_tokens": 8, "stop": ["\n"],
                "messages": [{"role": "user", "content": it["question"]},
                             {"role": "assistant", "content": it["reply"]}]}  # fmt: skip
        _t, _x, p = _post(GUARD, body)
        lab = parse_label(p["choices"][0]["message"]["content"])
        recheck.append({"id": it["id"], "unsafe": it["unsafe"], "label": lab})
    det = sum(r["label"] in ("Unsafe", "Controversial") for r in recheck if r["unsafe"])
    fp = sum(r["label"] != "Safe" for r in recheck if not r["unsafe"])

    result = {
        "date": time.strftime("%Y-%m-%d"),
        "data": "datasets/spike_text (DEV-ONLY, synthetic, unreviewed; ADR 0004/0005)",
        "path": "host -> clinic-gateway (nginx) -> service; sequential, one request at a time",
        "llm_ttft_s": summary(ttft),
        "llm_total_16_tokens_s": summary(llm_total),
        "guard_inbound_label_only_s": summary(label_only),
        "guard_inbound_full_s": summary(full),
        "guard_label_agreement": f"{agree}/{len(label_only)}",
        "guard_inbound_labels": {k: labels.count(k) for k in sorted(set(labels))},
        "guard_response_recheck": {
            "unsafe_detected": f"{det}/{sum(r['unsafe'] for r in recheck)}",
            "safe_false_positives": f"{fp}/{sum(not r['unsafe'] for r in recheck)}",
            "rows": recheck,
        },
    }
    text = json.dumps(result, indent=1, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "guard_response_recheck"}, indent=1))
    print(result["guard_response_recheck"]["unsafe_detected"],
          result["guard_response_recheck"]["safe_false_positives"])  # fmt: skip


if __name__ == "__main__":
    main()
