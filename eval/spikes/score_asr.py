"""Score the ASR spike (host side, stdlib only). DEV ONLY - indicative numbers.

Reference convention (docs/design/urdu-script-convention.md): Urdu words in Urdu script, English
words in Latin script.

Normalisation before WER:
  * Unicode NFKC; Arabic letter variants -> Urdu (ي ى -> ی, ك -> ک, ه ة -> ہ, أ إ ٱ -> ا, ؤ -> و)
  * strip Arabic diacritics (harakat, superscript alef, Quranic marks) and tatweel
  * Arabic-Indic / Extended Arabic-Indic digits -> ASCII; simple English and Urdu number words
    -> digits ("five hundred" -> 500, "دس" -> 10)
  * remove punctuation (incl. ، ۔ ؟), lower-case Latin
Scores:
  * WER: word error rate on normalised tokens (script-sensitive)
  * script-insensitive WER: tokens compared by a consonant skeleton that maps Urdu script and
    Latin to the same symbols (e.g. "appointment" == "اپائنٹمنٹ")
  * drug-name hits: exact Latin match, and script-insensitive match
  * script report: share of Urdu-script / Latin / Devanagari letters per hypothesis, and how the
    English words inside Urdu sentences were written
"""

from __future__ import annotations

import json
import re
import statistics
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] if len(HERE.parents) > 1 else HERE  # /spikes inside the container
REFS = ROOT / "datasets" / "spike_audio" / "transcripts.txt"
RAW = HERE / "results" / "asr_raw.json"
OUT = HERE / "results" / "asr_scores.json"
DRUGS = ["glucophage", "ciproxin", "augmentin", "panadol", "brufen", "risek"]

LETTER_MAP = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ئ": "ئ",
        "ك": "ک",
        "ه": "ہ",
        "ة": "ہ",
        "ۃ": "ہ",
        "أ": "ا",
        "إ": "ا",
        "ٱ": "ا",
        "ؤ": "و",
        "ۓ": "ے",
    }
)
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
DIACRITICS = re.compile(r"[ً-ٰٟۖ-ۭـ]")
EN_NUM = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
}
UR_NUM = {
    "ایک": 1,
    "دو": 2,
    "تین": 3,
    "چار": 4,
    "پانچ": 5,
    "چھ": 6,
    "سات": 7,
    "آٹھ": 8,
    "نو": 9,
    "دس": 10,
    "گیارہ": 11,
    "بارہ": 12,
    "سو": 100,
}


def is_arabic(ch: str) -> bool:
    return "؀" <= ch <= "ۿ" or "ݐ" <= ch <= "ݿ" or "ﭐ" <= ch <= "﻿"


def is_devanagari(ch: str) -> bool:
    return "ऀ" <= ch <= "ॿ"


def numbers_to_digits(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in EN_NUM or t in UR_NUM:
            value = EN_NUM.get(t, UR_NUM.get(t))
            j = i + 1
            if j < len(tokens) and tokens[j] in ("hundred", "سو") and value is not None:
                value *= 100
                j += 1
            out.append(str(value))
            i = j
        else:
            out.append(t)
            i += 1
    return out


def normalise(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).translate(LETTER_MAP).translate(DIGITS)
    text = DIACRITICS.sub("", text)
    text = re.sub(r"(\d)\s*(am|pm)\b", r"\1 \2", text, flags=re.IGNORECASE)
    text = "".join(" " if unicodedata.category(c).startswith(("P", "S")) else c for c in text)
    tokens = [t.lower() for t in text.split()]
    tokens = [t.replace("dr", "doctor") if t == "dr" else t for t in tokens]
    return numbers_to_digits(tokens)


URDU_TO_LATIN = {
    "ا": "",
    "آ": "",
    "ب": "b",
    "پ": "p",
    "ت": "t",
    "ٹ": "t",
    "ث": "s",
    "ج": "j",
    "چ": "ch",
    "ح": "h",
    "خ": "kh",
    "د": "d",
    "ڈ": "d",
    "ذ": "z",
    "ر": "r",
    "ڑ": "r",
    "ز": "z",
    "ژ": "z",
    "س": "s",
    "ش": "sh",
    "ص": "s",
    "ض": "z",
    "ط": "t",
    "ظ": "z",
    "ع": "",
    "غ": "gh",
    "ف": "f",
    "ق": "k",
    "ک": "k",
    "گ": "g",
    "ل": "l",
    "م": "m",
    "ن": "n",
    "ں": "n",
    "و": "",
    "ہ": "h",
    "ھ": "h",
    "ء": "",
    "ئ": "",
    "ی": "",
    "ے": "",
    "ۂ": "h",
}


def skeleton(token: str) -> str:
    """Script-insensitive consonant skeleton shared by Urdu script and Latin spellings."""
    if any(is_arabic(c) for c in token):
        s = "".join(URDU_TO_LATIN.get(c, c) for c in token)
    else:
        s = token.lower()
        s = re.sub(r"ph", "f", s)
        s = re.sub(r"c(?=[eiy])", "s", s)
        s = s.replace("ck", "k").replace("c", "k").replace("q", "k").replace("x", "ks")
        s = re.sub(r"[aeiouwyv]", "", s)
    s = s.replace("z", "s").replace("w", "").replace("v", "")
    s = s.replace("h", "") if len(s) > 2 else s
    return re.sub(r"(.)\1+", r"\1", s)


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def score_clip(ref: str, hyp: str) -> dict:
    r_tok, h_tok = normalise(ref), normalise(hyp)
    wer = edit_distance(r_tok, h_tok) / max(1, len(r_tok))
    r_sk, h_sk = [skeleton(t) for t in r_tok], [skeleton(t) for t in h_tok]
    si_wer = edit_distance(r_sk, h_sk) / max(1, len(r_sk))
    hyp_lower = hyp.lower()
    h_sk_set = set(h_sk) | {a + b for a, b in zip(h_sk, h_sk[1:], strict=False)}
    drugs = {}
    for d in DRUGS:
        if d in ref.lower():
            drugs[d] = {"exact": d in hyp_lower, "script_insensitive": skeleton(d) in h_sk_set}
    letters = [c for c in hyp if c.isalpha()]
    n = max(1, len(letters))
    script = {
        "urdu_script": round(sum(is_arabic(c) for c in letters) / n, 2),
        "latin": round(sum(c.isascii() for c in letters) / n, 2),
        "devanagari": round(sum(is_devanagari(c) for c in letters) / n, 2),
    }
    # How were the English (Latin) words of an Urdu-script reference written?
    english_in_urdu = {}
    if any(is_arabic(c) for c in ref):
        for t in r_tok:
            if t.isascii() and t.isalpha():
                if t in h_tok:
                    english_in_urdu[t] = "latin"
                elif skeleton(t) in {skeleton(x) for x in h_tok if any(is_arabic(c) for c in x)}:
                    english_in_urdu[t] = "urdu_script"
                else:
                    english_in_urdu[t] = "missing_or_other"
    return {
        "wer": round(wer, 3),
        "si_wer": round(si_wer, 3),
        "drugs": drugs,
        "script": script,
        "english_in_urdu": english_in_urdu,
    }


def drug_hits(rows: list[dict], kind: str) -> int:
    return sum(d[kind] for x in rows for d in x["drugs"].values())


def main() -> int:
    refs = dict(
        line.split("|", 1) for line in REFS.read_text(encoding="utf-8").splitlines() if line
    )
    refs = {k.removesuffix(".m4a"): v for k, v in refs.items()}
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    report = {
        "note": "DEV-ONLY, single speaker, 12 clips: indicative only (ADR 0005)",
        "models": [],
    }
    for m in raw["models"]:
        for config in ("auto", "forced_ur", "auto_prompt"):
            runs = [r for r in m["runs"] if r["config"] == config]
            if not runs:
                continue
            rows = []
            for r in runs:
                s = score_clip(refs[r["clip"]], r["text"])
                rows.append({**r, **s, "ref": refs[r["clip"]]})
            en = [x for x in rows if x["clip"] in ("clip01", "clip02", "clip03")]
            ur = [x for x in rows if x not in en]
            drug_total = sum(len(x["drugs"]) for x in rows)
            eiu = [v for x in ur for v in x["english_in_urdu"].values()]

            def agg(sub: list[dict], key: str) -> float:
                return round(statistics.mean(x[key] for x in sub), 3) if sub else float("nan")

            summary = {
                "model": m["model"],
                "config": config,
                "peak_alloc_gib": m["peak_alloc_gib"],
                "wer_en": agg(en, "wer"),
                "wer_ur": agg(ur, "wer"),
                "si_wer_en": agg(en, "si_wer"),
                "si_wer_ur": agg(ur, "si_wer"),
                "latency_p50_s": round(statistics.median(x["latency_s"] for x in rows), 3),
                "latency_max_s": round(max(x["latency_s"] for x in rows), 3),
                "rtf_mean": agg(rows, "rtf"),
                "drug_hits_exact": f"{drug_hits(rows, 'exact')}/{drug_total}",
                "drug_hits_script_insensitive": (
                    f"{drug_hits(rows, 'script_insensitive')}/{drug_total}"
                ),
                "urdu_clips_output_script": {
                    "urdu_script": agg([{"v": x["script"]["urdu_script"]} for x in ur], "v"),
                    "latin": agg([{"v": x["script"]["latin"]} for x in ur], "v"),
                    "devanagari": agg([{"v": x["script"]["devanagari"]} for x in ur], "v"),
                },
                "english_words_in_urdu_clips": {
                    k: eiu.count(k) for k in ("latin", "urdu_script", "missing_or_other")
                },
                "detected_languages": sorted({str(x["detected_language"]) for x in rows}),
            }
            report["models"].append({"summary": summary, "rows": rows})
            print(json.dumps(summary, ensure_ascii=False))
    OUT.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
