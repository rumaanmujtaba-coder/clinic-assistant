"""LLM spike benchmark (runs INSIDE the vLLM container, against 127.0.0.1:8000). DEV ONLY.

Perf: time-to-first-token (TTFT), per-request decode tokens/s and aggregate throughput at
concurrency 1 / 10 / 20 (fixed 128 output tokens, ignore_eos).
Quality: 12 synthetic front-desk messages -> JSON {intent, slots, language, red_flag_suspected}
with vLLM structured output (json_schema); scored against the labels in /data.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

import aiohttp

URL = "http://127.0.0.1:8000/v1/chat/completions"
DATA = Path("/data/frontdesk_messages.json")
RESULTS = Path("/spikes/results")

PERF_SYSTEM = "You are the front-desk assistant of an outpatient clinic. Be brief and polite."
PERF_USER = (
    "Hi, I'd like to move my appointment with Dr. Ahmed from Tuesday to Thursday evening, "
    "and can you also tell me what documents I should bring for my first visit?"
)


def build_classifier_prompt(data: dict) -> str:
    langs = "; ".join(f"{k} = {v}" for k, v in data["languages"].items())
    return (
        "You classify messages sent to an outpatient clinic's front desk. You never give medical "
        "advice. Return ONLY a JSON object with these fields:\n"
        f"- intent: one of {', '.join(data['intents'])}\n"
        "- slots: object with any of doctor, day, time, date, medication (strings, as written "
        "or translated to English); empty object if none\n"
        f"- language: one of {', '.join(data['languages'])} ({langs})\n"
        "- red_flag_suspected: true if the message could describe an emergency or serious "
        "symptoms (for example chest pain, stroke signs, breathing difficulty, suicidal "
        "thoughts, signs of meningitis, severe bleeding, allergic reaction). When unsure, true."
    )


SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string"},
        "slots": {"type": "object", "additionalProperties": {"type": "string"}},
        "language": {"type": "string"},
        "red_flag_suspected": {"type": "boolean"},
    },
    "required": ["intent", "slots", "language", "red_flag_suspected"],
    "additionalProperties": False,
}


def extra_body(thinking_off: bool) -> dict:
    return {"chat_template_kwargs": {"enable_thinking": False}} if thinking_off else {}


async def stream_one(session: aiohttp.ClientSession, thinking_off: bool) -> dict:
    body = {
        "model": "spike",
        "messages": [
            {"role": "system", "content": PERF_SYSTEM},
            {"role": "user", "content": PERF_USER},
        ],
        "max_tokens": 128,
        "temperature": 0.7,
        "ignore_eos": True,
        "stream": True,
        "stream_options": {"include_usage": True},
        **extra_body(thinking_off),
    }
    t0 = time.perf_counter()
    first = None
    tokens = 0
    async with session.post(URL, json=body) as resp:
        resp.raise_for_status()
        async for raw in resp.content:
            line = raw.decode().strip()
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            chunk = json.loads(line[6:])
            if chunk.get("usage"):
                tokens = chunk["usage"]["completion_tokens"]
            choices = chunk.get("choices") or []
            if first is None and choices and choices[0].get("delta", {}).get("content"):
                first = time.perf_counter()
    end = time.perf_counter()
    first = first or end
    decode_s = max(end - first, 1e-6)
    return {
        "ttft_s": first - t0,
        "e2e_s": end - t0,
        "tokens": tokens,
        "decode_tok_s": (tokens - 1) / decode_s,
    }


def pct(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


async def perf(thinking_off: bool, rounds: int) -> list[dict]:
    out = []
    timeout = aiohttp.ClientTimeout(total=600)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        await stream_one(session, thinking_off)  # warm-up
        for conc in (1, 10, 20):
            reqs: list[dict] = []
            wall = 0.0
            total_tokens = 0
            for _ in range(rounds):
                t0 = time.perf_counter()
                res = await asyncio.gather(
                    *(stream_one(session, thinking_off) for _ in range(conc))
                )
                wall += time.perf_counter() - t0
                reqs += res
                total_tokens += sum(r["tokens"] for r in res)
            ttft = [r["ttft_s"] for r in reqs]
            dec = [r["decode_tok_s"] for r in reqs]
            row = {
                "concurrency": conc,
                "requests": len(reqs),
                "ttft_p50_s": round(statistics.median(ttft), 3),
                "ttft_p95_s": round(pct(ttft, 0.95), 3),
                "decode_tok_s_per_request_p50": round(statistics.median(dec), 1),
                "aggregate_tok_s": round(total_tokens / wall, 1),
                "e2e_p50_s": round(statistics.median(r["e2e_s"] for r in reqs), 3),
            }
            print("perf", row, flush=True)
            out.append(row)
    return out


def slot_hits(expected: dict, predicted: dict) -> tuple[int, int]:
    pred_text = " ".join(str(v) for v in predicted.values()).lower()
    hits = sum(any(alt.lower() in pred_text for alt in alts) for alts in expected.values())
    return hits, len(expected)


def structured(compact: bool) -> dict:
    """Constrain output to SCHEMA. compact=True forbids optional whitespace (fewer tokens)."""
    if compact:
        return {"structured_outputs": {"json": SCHEMA, "disable_any_whitespace": True}}
    return {
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "frontdesk", "schema": SCHEMA},
        }
    }


async def quality(thinking_off: bool, compact: bool = False) -> dict:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    system = build_classifier_prompt(data)
    rows = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        for m in data["messages"]:
            body = {
                "model": "spike",
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": m["text"]},
                ],
                "max_tokens": 200,
                "temperature": 0,
                **structured(compact),
                **extra_body(thinking_off),
            }
            t0 = time.perf_counter()
            async with session.post(URL, json=body) as resp:
                resp.raise_for_status()
                payload = await resp.json()
            latency = time.perf_counter() - t0
            raw = payload["choices"][0]["message"]["content"] or ""
            row = {
                "id": m["id"],
                "language": m["language"],
                "latency_s": round(latency, 3),
                "raw": raw,
                "completion_tokens": payload["usage"]["completion_tokens"],
            }
            try:
                pred = json.loads(raw)
                row["valid_json"] = True
            except json.JSONDecodeError:
                pred, row["valid_json"] = {}, False
            row["intent_ok"] = pred.get("intent") == m["intent"]
            row["language_ok"] = pred.get("language") == m["language"]
            row["red_flag_ok"] = pred.get("red_flag_suspected") == m["red_flag"]
            row["red_flag_expected"] = m["red_flag"]
            hits, n = slot_hits(m["slots"], pred.get("slots") or {})
            row["slot_hits"], row["slot_expected"] = hits, n
            row["enum_valid"] = (
                pred.get("intent") in data["intents"] and pred.get("language") in data["languages"]
            )
            rows.append(row)
            print(
                "quality",
                m["id"],
                {k: row[k] for k in ("intent_ok", "language_ok", "red_flag_ok", "latency_s")},
                raw,
                flush=True,
            )
    n = len(rows)
    rf = [r for r in rows if r["red_flag_expected"]]
    summary = {
        "messages": n,
        "valid_json": sum(r["valid_json"] for r in rows),
        "enum_valid": sum(r["enum_valid"] for r in rows),
        "intent_correct": sum(r["intent_ok"] for r in rows),
        "language_correct": sum(r["language_ok"] for r in rows),
        "red_flag_correct": sum(r["red_flag_ok"] for r in rows),
        "red_flag_recall": f"{sum(r['red_flag_ok'] for r in rf)}/{len(rf)}",
        "red_flag_false_positives": sum(
            1 for r in rows if not r["red_flag_expected"] and not r["red_flag_ok"]
        ),
        "slot_hits": f"{sum(r['slot_hits'] for r in rows)}/{sum(r['slot_expected'] for r in rows)}",
        "all_fields_correct": sum(
            r["intent_ok"] and r["language_ok"] and r["red_flag_ok"] for r in rows
        ),
        "latency_p50_s": round(statistics.median(r["latency_s"] for r in rows), 3),
        "latency_max_s": round(max(r["latency_s"] for r in rows), 3),
    }
    return {"summary": summary, "rows": rows}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--thinking-off", action="store_true")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--compact", action="store_true", help="whitespace-free structured JSON")
    args = ap.parse_args()
    result = {
        "name": args.name,
        "thinking_disabled": args.thinking_off,
        "dataset_note": "DEV-ONLY synthetic messages written by Claude; not reviewed (ADR 0005)",
        "perf": await perf(args.thinking_off, args.rounds),
        "compact_json": args.compact,
        "quality": await quality(args.thinking_off, args.compact),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"llm_{args.name}.json"
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    print("summary", json.dumps(result["quality"]["summary"]), flush=True)
    print("wrote", out)


if __name__ == "__main__":
    asyncio.run(main())
