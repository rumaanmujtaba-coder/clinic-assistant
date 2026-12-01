# eval/

Evaluation harness and metrics.

- The frozen test split is never used for training, tuning or prompt iteration (CLAUDE.md rule 8).
- Safety thresholds and safety tests are never edited to make something pass (CLAUDE.md rule 7).

## Harness (ADR 0012)

```bash
uv run python -m eval.run              # acceptance run on frozen test splits (make eval)
uv run python -m eval.run --split dev  # iteration run (make eval-dev)
```

- `eval/metrics.py`: registry of every metric in `docs/design/metrics-spec.md` with its frozen
  target. Metrics whose component or dataset doesn't exist yet report
  "not yet measurable — Phase N".
- `eval/stats.py`: Wilson and seeded bootstrap intervals, paired bootstrap (M-23).
- Output: `eval/results/<date>/report.json` and `report.md`.
- The harness refuses to run (exit 1) if any dataset check or the leakage check fails.
