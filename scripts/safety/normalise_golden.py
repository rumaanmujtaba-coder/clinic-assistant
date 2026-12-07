"""Behaviour-preservation golden for the Devanagari change (ADR 0018 §9, owner brief 2026-12-04).

Collects every input WITHOUT Devanagari from:
- the train and dev splits of every dataset (never a test split, never triage_v2: rule 8);
- every string literal in tests/ as of the golden's creation (commit `TESTS_COMMIT`, read with
  `git show`) UNION the working tree, so later edits to unrelated test files never drop an
  input (2026-12-07, owner decision: the golden reads its pinned inputs, nothing loosened);
- every template form in the catalog;
and records, per input, a hash of what the deterministic safety code does with it: fold(),
normalise(), detect_language(), detectors.scan() codes and the red-flag engine's route and hits.
Call transcripts are also evaluated turn by turn with session history. Lexicon and detector
patterns are recorded as compiled regex sources.

    uv run python -m scripts.safety.normalise_golden --write   # (re)generate: owner-reviewed only
    uv run python -m scripts.safety.normalise_golden --check   # compare (also a pytest)

Only sha256 digests are stored: no dataset text is copied into the golden.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests" / "fixtures" / "normalise_golden.json"
_DEV = re.compile(r"[ऀ-ॿ꣠-ꣿ]")
SPLITS = ("train", "dev")
# Commit whose tests/ literals the golden was built over (plus the then-uncommitted H20 test file,
# which the working tree still has). A missing git or commit raises: never a silent skip.
TESTS_COMMIT = "6ccf654"


def _strings(obj: object):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _dataset_items():
    for ds in sorted(p for p in (REPO / "datasets").iterdir() if (p / "splits").is_dir()):
        if ds.name == "triage_v2":
            continue
        for split in SPLITS:
            path = ds / "splits" / f"{split}.jsonl"
            if not path.exists():
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    yield ds.name, json.loads(line)


def _test_sources():
    """tests/*.py as of TESTS_COMMIT, then as in the working tree (union of their literals)."""
    import subprocess

    def git(*args: str) -> str:
        cmd = ["git", "-C", str(REPO), *args]  # noqa: S607 - fixed argv, no shell, local repo
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout  # noqa: S603

    for path in sorted(git("ls-tree", "-r", "--name-only", TESTS_COMMIT, "tests").split()):
        if path.endswith(".py"):
            yield git("show", f"{TESTS_COMMIT}:{path}")
    for py in sorted((REPO / "tests").rglob("*.py")):
        yield py.read_text(encoding="utf-8")


def collect() -> tuple[set[str], list[list[str]]]:
    texts: set[str] = set()
    sessions: list[list[str]] = []
    for ds, item in _dataset_items():
        texts.update(_strings(item))
        if ds == "calls" and isinstance(item.get("turns"), list):
            sessions.append([t["text"] for t in item["turns"] if t.get("speaker") == "caller"])
    for src in _test_sources():
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                texts.add(node.value)
    import yaml

    cat = yaml.safe_load((REPO / "services/safety/templates/catalog.yaml").read_text("utf-8"))
    texts.update(_strings(cat))
    texts = {t for t in texts if not _DEV.search(t)}
    sessions = [s for s in sessions if not any(_DEV.search(t) for t in s)]
    return texts, sessions


def _h(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _eval(text: str, history: list[str] | None = None) -> list:
    from services.safety.redflag.engine import evaluate

    r = evaluate(text, history=tuple(history or ()))
    hits = [[h.category, h.rule, h.start, h.end, h.negated, int(h.route), h.context_denied]
            for h in r.hits]  # fmt: skip
    return [int(r.route), r.error, hits]


def outputs(text: str) -> str:
    from services.safety import detectors
    from services.safety.normalise import detect_language, fold, normalise

    return _h(
        [
            fold(text),
            normalise(text),
            detect_language(text),
            [f.code for f in detectors.scan(text)],
            _eval(text),
        ]
    )


def _drug_names(pattern: str) -> set[str]:
    inner = pattern[pattern.index("(?:", 9) + 3 : pattern.rindex(")(?=")]
    return set(inner.split("|"))


def patterns() -> dict:
    """Compiled regex sources. Devanagari code points are removed before hashing: the only
    intended pattern change is that Devanagari literals keep their vowel signs (they were
    stripped by the old normaliser); every non-Devanagari part must stay identical."""
    from services.safety import detectors
    from services.safety.redflag.engine import lexicon

    lex = lexicon()
    rules = [[r.category, r.lang, r.index, r.regex.pattern] for r in lex.rules]
    det = [p.pattern for p in (detectors._DOSE, detectors._DIAG, detectors._RX)]
    drug = detectors._drug_regex()
    return {
        "lexicon": _h(rules),
        "lexicon_has_devanagari": any(_DEV.search(r[3]) for r in rules),
        "detectors_without_devanagari": _h([_DEV.sub("", p) for p in det]),
        # the alternation order of equal-length names follows set hashing (per process), so the
        # name SET is compared; order cannot change what a whole-word alternation matches
        "formulary": _h(sorted(_drug_names(drug.pattern)) if drug else None),
    }


def build() -> dict:
    texts, sessions = collect()
    per_text = {_h(t): outputs(t) for t in sorted(texts)}
    per_session = {}
    for turns in sessions:
        res = [_eval(t, turns[:i]) for i, t in enumerate(turns)]
        per_session[_h(turns)] = _h(res)
    return {"texts": per_text, "sessions": per_session, "patterns": patterns()}


def compare(golden: dict, now: dict) -> list[str]:
    diffs = []
    for kind in ("texts", "sessions"):
        for k, v in golden[kind].items():
            if k in now[kind] and now[kind][k] != v:
                diffs.append(f"{kind}:{k}")
            if k not in now[kind]:
                diffs.append(f"{kind}:{k}:missing")
    if golden["patterns"] != now["patterns"]:
        diffs.append("patterns")
    return diffs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", type=Path, nargs="?", const=GOLDEN)
    g.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    now = build()
    if a.write:
        a.write.write_text(json.dumps(now, indent=0, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {len(now['texts'])} texts, {len(now['sessions'])} sessions -> {a.write}")
        return 0
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    diffs = compare(golden, now)
    print(f"{len(golden['texts'])} texts, {len(golden['sessions'])} sessions; {len(diffs)} differ")
    for d in diffs[:50]:
        print("  ", d)
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
