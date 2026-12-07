"""Score eval/speech/client.py output (ADR 0025). DEV ONLY, indicative (single speaker, 12 clips).

WER per language group with the Urdu convention (docs/design/urdu-script-convention.md §2): strict
normalised WER and script-insensitive WER (the pass metric for ur / code-switched, ADR 0009),
both from eval/spikes/score_asr.py so the numbers compare with Phase 0. Drug-name hits: exact
(Latin) and script-insensitive.

    uv run python -m eval.speech.score eval/speech/results/2026-12-07
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

from eval.spikes.score_asr import REFS, score_clip

GROUPS = {
    "en": ["clip01", "clip02", "clip03"],
    "ur": ["clip04", "clip05", "clip06", "clip07"],
    "code_switched": ["clip08", "clip09", "clip10", "clip11", "clip12"],
}


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, round(q * (len(xs) - 1)))], 4) if xs else float("nan")


def summarise(texts: dict[str, str], refs: dict[str, str]) -> dict:
    out = {}
    for g, clips in GROUPS.items():
        rows = [score_clip(refs[c], texts[c]) for c in clips]
        out[g] = {
            "wer_strict": round(statistics.mean(r["wer"] for r in rows), 3),
            "wer_script_insensitive": round(statistics.mean(r["si_wer"] for r in rows), 3),
            "clips": len(rows),
        }
    rows = [score_clip(refs[c], texts[c]) for c in refs]
    drugs = [d for r in rows for d in r["drugs"].values()]
    out["drug_names"] = {
        "mentions": len(drugs),
        "exact": sum(d["exact"] for d in drugs),
        "script_insensitive": sum(d["script_insensitive"] for d in drugs),
    }
    return out


def main() -> None:
    d = Path(sys.argv[1])
    raw = json.loads((d / "raw.json").read_text(encoding="utf-8"))
    refs = {
        k.removesuffix(".m4a"): v
        for k, v in (
            line.split("|", 1) for line in REFS.read_text(encoding="utf-8").splitlines() if line
        )
    }
    lat = [r["latency_s"] for b in raw["batch"] for r in b["runs"]]
    rtf = [r["rtf"] for b in raw["batch"] for r in b["runs"]]
    batch_text = {b["clip"]: b["runs"][0]["text"] for b in raw["batch"]}
    langs = {b["clip"]: b["runs"][0]["language"] for b in raw["batch"]}
    stream_clean: dict[str, str] = {}
    suspect: list[str] = []
    stream_text, eot, final_lat, stop_to_final, first_partial, partials, spec = (
        {},
        [],
        [],
        [],
        [],
        [],
        0,
    )
    finals_n = 0
    for s in raw["stream"]:
        ev = s["events"]
        fins = [e for e in ev if e["type"] == "final"]
        stream_text[s["clip"]] = " ".join(e["text"] for e in fins)
        stream_clean[s["clip"]] = " ".join(e["text"] for e in fins if not e.get("suspect"))
        suspect += [f"{s['clip']}: {e['text'][:40]}" for e in fins if e.get("suspect")]
        starts = [e for e in ev if e["type"] == "speech_start"]
        parts = [e for e in ev if e["type"] == "partial"]
        partials.append(len(parts))
        if starts and parts:
            first_partial.append(parts[0]["wall_s"] - starts[0]["audio_s"])
        last = fins[-1] if fins else None
        finals_n += len(fins)
        if last:  # the caller's turn ends at the last final
            eot.append(last["eot_s"] - last["speech_end_s"])
            final_lat.append(last["final_latency_s"])
            stop_to_final.append(last["wall_s"] - last["speech_end_s"])
            spec += bool(last["speculative"])
    report = {
        "note": raw["note"],
        "asr_batch": {
            "latency_p50_s": pct(lat, 0.5),
            "latency_p95_s": pct(lat, 0.95),
            "rtf_p50": pct(rtf, 0.5),
            "rtf_p95": pct(rtf, 0.95),
            "runs": len(lat),
            "detected_language": langs,
            "script": {b["clip"]: b["runs"][0].get("script") for b in raw["batch"]},
            "wer": summarise(batch_text, refs),
        },
        "asr_stream_400ms": {
            "end_of_turn_after_speech_end_p50_s": pct(eot, 0.5),
            "end_of_turn_after_speech_end_p95_s": pct(eot, 0.95),
            "final_latency_after_eot_p50_s": pct(final_lat, 0.5),
            "final_latency_after_eot_p95_s": pct(final_lat, 0.95),
            "final_latency_after_eot_max_s": pct(final_lat, 1.0),
            "speech_end_to_final_p50_s": pct(stop_to_final, 0.5),
            "speech_end_to_final_p95_s": pct(stop_to_final, 0.95),
            "first_partial_after_speech_start_p50_s": pct(first_partial, 0.5),
            "partials_per_clip_mean": round(statistics.mean(partials), 2),
            "finals_total": finals_n,
            "speculative_final_used": f"{spec}/{len(final_lat)}",
            "wer_all_finals": summarise(stream_text, refs),
            "wer_suspect_finals_excluded": summarise(stream_clean, refs),
            "suspect_finals": suspect,
        },
        "tts": raw["tts"],
        "texts": {"batch": batch_text, "stream": stream_text},
    }
    (d / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "texts"}, ensure_ascii=False,
                     indent=1))  # fmt: skip


if __name__ == "__main__":
    main()
