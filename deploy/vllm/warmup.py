"""Warm-up for clinic-llm / clinic-guard (ADR 0015). Runs in the background next to vLLM.

Waits for /health, sends one short synthetic request (first request pays CUDA/kernel set-up),
then writes /tmp/clinic-ready. The compose healthcheck requires that marker AND a live /health,
so a service is "healthy" only after it has answered a real request. Standard library only.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

PORT = int(os.environ.get("CLINIC_PORT", "8000"))
NAME = os.environ.get("CLINIC_SERVED_NAME", "model")
BASE = f"http://127.0.0.1:{PORT}"
DEADLINE_S = float(os.environ.get("CLINIC_WARMUP_DEADLINE_S", "900"))
# Synthetic, PHI-free warm-up text. CLINIC_WARMUP_KIND: chat (default) | embed | score
# (pooling runners in the standalone profile, ADR 0016).
KIND = os.environ.get("CLINIC_WARMUP_KIND", "chat")
_Q = "Hello, what time does the clinic open?"
PATH, BODY = {
    "chat": (
        "/v1/chat/completions",
        {
            "model": NAME,
            "messages": [{"role": "user", "content": _Q}],
            "max_tokens": 4,
            "temperature": 0,
        },
    ),
    "embed": ("/v1/embeddings", {"model": NAME, "input": _Q}),
    "score": ("/v1/score", {"model": NAME, "text_1": _Q, "text_2": "The clinic opens at 9."}),
}[KIND]


def main() -> int:
    t0 = time.monotonic()
    while time.monotonic() - t0 < DEADLINE_S:
        try:
            with urllib.request.urlopen(f"{BASE}/health", timeout=2) as r:  # noqa: S310 - localhost
                if r.status == 200:
                    break
        except OSError:
            pass
        time.sleep(2)
    else:
        print("clinic-warmup: /health never came up", file=sys.stderr, flush=True)
        return 1
    req = urllib.request.Request(  # noqa: S310 - localhost
        f"{BASE}{PATH}",
        data=json.dumps(BODY).encode(),
        headers={"Content-Type": "application/json"},
    )
    t1 = time.monotonic()
    with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310 - localhost
        json.loads(r.read())
    with open("/tmp/clinic-ready", "w") as fh:  # noqa: S108 - container-private marker
        fh.write(f"{time.monotonic() - t1:.3f}\n")
    print(f"clinic-warmup: ready (warm-up request {time.monotonic() - t1:.2f} s)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
