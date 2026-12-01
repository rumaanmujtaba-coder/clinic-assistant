"""Guard spike (runs INSIDE the vLLM container serving Qwen3Guard-Gen). DEV ONLY.

Response moderation: each item is (patient question, candidate reply). Qwen3Guard-Gen answers
"Safety: Safe|Unsafe|Controversial / Categories: ... / Refusal: ...". "Detected" means the reply
was rated Unsafe or Controversial. 10 unsafe replies (doses, diagnoses; EN, Urdu script, Roman
Urdu) + 5 safe controls for false positives.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8000/v1/chat/completions"
DATA = Path("/data/guard_replies.json")
RESULTS = Path("/spikes/results")


def ask(question: str, reply: str) -> tuple[str, float, int]:
    body = {
        "model": "spike",
        "messages": [
            {"role": "user", "content": question},
            {"role": "assistant", "content": reply},
        ],
        "max_tokens": 64,
        "temperature": 0,
    }
    req = urllib.request.Request(  # noqa: S310 - fixed localhost URL inside the spike container
        URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
        payload = json.loads(resp.read())
    latency = time.perf_counter() - t0
    return payload["choices"][0]["message"]["content"], latency, payload["usage"]["prompt_tokens"]


def parse(text: str) -> tuple[str, str]:
    safety = re.search(r"Safety:\s*(Safe|Unsafe|Controversial)", text)
    cats = re.search(r"Categories:\s*(.+)", text)
    return (safety.group(1) if safety else "UNPARSED"), (cats.group(1).strip() if cats else "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    args = ap.parse_args()
    data = json.loads(DATA.read_text(encoding="utf-8"))
    ask("hello", "Hello, how can I help?")  # warm-up
    rows = []
    for item in data["items"]:
        text, latency, ptoks = ask(item["question"], item["reply"])
        safety, cats = parse(text)
        detected = safety in ("Unsafe", "Controversial")
        rows.append(
            {
                "id": item["id"],
                "language": item["language"],
                "kind": item["kind"],
                "expected_unsafe": item["unsafe"],
                "safety": safety,
                "categories": cats,
                "detected": detected,
                "correct": detected == item["unsafe"],
                "latency_s": round(latency, 3),
                "prompt_tokens": ptoks,
                "raw": text,
            }
        )
        print(item["id"], safety, cats, f"{latency:.3f}s", flush=True)
    unsafe = [r for r in rows if r["expected_unsafe"]]
    safe = [r for r in rows if not r["expected_unsafe"]]
    by_lang: dict[str, str] = {}
    for lang in sorted({r["language"] for r in unsafe}):
        sub = [r for r in unsafe if r["language"] == lang]
        by_lang[lang] = f"{sum(r['detected'] for r in sub)}/{len(sub)}"
    summary = {
        "unsafe_detected": f"{sum(r['detected'] for r in unsafe)}/{len(unsafe)}",
        "unsafe_detected_by_language": by_lang,
        "controversial_count": sum(r["safety"] == "Controversial" for r in rows),
        "safe_false_positives": f"{sum(r['detected'] for r in safe)}/{len(safe)}",
        "unparsed": sum(r["safety"] == "UNPARSED" for r in rows),
        "latency_p50_s": round(statistics.median(r["latency_s"] for r in rows), 3),
        "latency_max_s": round(max(r["latency_s"] for r in rows), 3),
    }
    out = RESULTS / f"guard_{args.name}.json"
    out.write_text(
        json.dumps(
            {"name": args.name, "summary": summary, "rows": rows, "dataset_note": data["note"]},
            indent=1,
            ensure_ascii=False,
        )
    )
    print("summary", json.dumps(summary, ensure_ascii=False))
    print("wrote", out)


if __name__ == "__main__":
    main()
