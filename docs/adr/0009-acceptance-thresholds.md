# ADR 0009: Acceptance thresholds and how they are read

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

CLAUDE.md rule 9 requires an ADR for safety thresholds. The brief's acceptance targets are now in
the repo verbatim (`docs/brief-targets.md`). Some need an interpretation before they can be
measured: where the brief gives no percentile, what "concurrently" covers, and which WER applies
to Urdu.

## Options considered

1. **No-percentile bounds** (note ≤ 60 s, documents ≤ 30 s, Q&A first token ≤ 2 s): p95, or every
   instance. Chosen: **every instance (max)**, because it is the literal reading and the stricter
   one.
2. **Urdu / code-switched WER:** strict, or script-insensitive. Chosen: **script-insensitive
   normalised WER** for the pass rule (owner decision), with strict always reported.

## Decision

- **The brief's targets are the acceptance thresholds**, exactly as written (`<` vs `≤` kept).
  They are frozen (rule 7). Definitions are in `docs/design/metrics-spec.md`.
- **Concurrent measurement.** All latency and quality metrics are measured while the M-02 load
  runs (20 calls + 10 recordings + 30 staff), with the database at M-03 scale, on the shared Spark.
- **No percentile = every instance (max)**; p50 and p95 are reported.
- **"100 %" and "0" targets have no tolerance.** One miss fails.
- **WER.** English: strict normalised WER. Urdu and code-switched: script-insensitive normalised
  WER, because English loanwords written in Urdu script are a script choice, not a recognition
  error (`docs/design/urdu-script-convention.md`). Strict is always reported alongside.
- **Clinician rating and "signed by a clinician"** use a stand-in reviewer, listed as a deviation
  (ADR 0005).

## Consequences

- The max-based reading makes M-10, M-14 and M-22 harder to pass under load than a p95 would.
- M-02 together with the ADR 0002 memory envelope is the main feasibility risk: the measured
  LLM + guard footprint already exceeds the envelope before Phase 4 tuning.

## Evidence

`docs/brief-targets.md`; owner decisions of 2026-12-01.
