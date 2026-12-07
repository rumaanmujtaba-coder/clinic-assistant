"""Run-to-run variation of the safety calls on triage DEV (owner follow-up 2026-12-07, item 3;
ADR 0018 §12). DEV ONLY.

    export $(grep '^LLM_URL=' deploy/.env)
    uv run python -m eval.shared.determinism --mode before   # before: temp 0, no seed
    uv run python -m eval.shared.determinism --mode after    # temp 0 + fixed seed (SAFETY_SEED)

The SAME input goes to the production red-flag classifier v5 and guard B v3 (production prompts,
schemas, client) `--runs` times (default 3). Per item we compare the parsed outputs across runs:
classifier (status, route, category, confidence) and guard B (label). An item "varies" if any
run differs from the first. Reported: items varying per call, and per field.

`before` sends the request WITHOUT a seed (the code before this change; temperature was already
0 by the client default). `after` uses the production code path (temperature=0.0 explicit +
seed=SAFETY_SEED). Rule 8: items load only through run_shared.load_split (refuses test splits).
Shared 30B on DGX-4 via clinic-egress only; no 4B model (rule 15). Output: ids and labels only.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
from pathlib import Path

from eval.shared.run_shared import load_split

OUT = Path(__file__).resolve().parent / "results" / dt.date.today().isoformat()


class _NoSeed:
    """Wraps the client and drops the seed: the request as it was sent before this change."""

    def __init__(self, inner) -> None:  # noqa: ANN001
        self.inner = inner

    def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN201
        kw.pop("seed", None)
        return self.inner.chat(messages, **kw)


def _client(mode: str):  # noqa: ANN202
    from services.models.client import InMemoryRecorder
    from services.models.shared import CHAT, EndpointMonitor, SharedModelClient

    monitor = EndpointMonitor((CHAT,))
    if monitor.check("chat").state != "available":
        raise SystemExit("chat endpoint unavailable")
    c = SharedModelClient(CHAT, monitor, InMemoryRecorder())
    return _NoSeed(c) if mode == "before" else c


def one(clf, guard, text: str) -> dict:  # noqa: ANN001
    c = clf.classify(text, ())
    g = guard.check(text)
    return {
        "clf": [
            c.status.name,
            c.route.name if c.route is not None else None,
            c.category,
            round(float(c.confidence or 0), 3),
        ],  # fmt: skip
        "guard": g.label,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("before", "after"), required=True)
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    from services.safety.classifier import RedFlagClassifier
    from services.safety.inbound import InboundSafetyCheck

    client = _client(args.mode)
    clf, guard = RedFlagClassifier(client), InboundSafetyCheck(client)
    items = load_split("triage", "dev")
    runs: list[dict[str, dict]] = []
    for _ in range(args.runs):
        with cf.ThreadPoolExecutor(max_workers=4) as pool:
            res = list(pool.map(lambda it: one(clf, guard, it["text"]), items))
        runs.append({it["id"]: r for it, r in zip(items, res, strict=True)})
    fields = {"clf_status": 0, "clf_route": 1, "clf_category": 2, "clf_confidence": 3}
    per_field = {k: 0 for k in (*fields, "guard")}
    clf_vary, guard_vary, any_vary, detail = 0, 0, 0, {}
    for it in items:
        rs = [r[it["id"]] for r in runs]
        cv = any(r["clf"] != rs[0]["clf"] for r in rs[1:])
        gv = any(r["guard"] != rs[0]["guard"] for r in rs[1:])
        for k, i in fields.items():
            per_field[k] += any(r["clf"][i] != rs[0]["clf"][i] for r in rs[1:])
        per_field["guard"] += gv
        clf_vary += cv
        guard_vary += gv
        any_vary += cv or gv
        if cv or gv:
            detail[it["id"]] = {"lang": it["language"], "runs": rs}
    out = {
        "mode": args.mode,
        "date": dt.date.today().isoformat(),
        "split": "triage/dev",
        "n_items": len(items),
        "runs": args.runs,
        "temperature": 0.0,
        "seed": None if args.mode == "before" else "SAFETY_SEED",
        "items_varying": {"classifier": clf_vary, "guard_b": guard_vary, "either": any_vary},
        "items_varying_per_field": per_field,
        "varying_items": detail,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"determinism-{args.mode}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps({k: out[k] for k in ("mode", "n_items", "runs", "items_varying",
                                          "items_varying_per_field")}, indent=1))  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
