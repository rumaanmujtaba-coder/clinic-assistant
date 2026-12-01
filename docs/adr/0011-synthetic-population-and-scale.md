# ADR 0011: Synthetic population, formulary, seed-only approval path, scale indexes

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

Later phases need realistic data, which must be synthetic only (rule 6):

- development and tests
- drug-name correction and the output guard
- evaluation at the brief's scale: 50,000 patients and 500,000 encounters

Approved notes and other approved artifacts must not bypass the database's `draft → approved`
enforcement (rule 3, ADR 0010). The main access paths also need to meet p95 < 50 ms at full
scale.

## Options considered

1. **Seeding approved rows.**
   - (a) Call `clinic_transition` per row. That needs a live session token per clinician and
     about 1M function calls.
   - (b) Disable triggers during the load. **Rejected:** it bypasses the constraints.
   - (c) A seed-only SECURITY DEFINER function that applies the same checks set-wise. **Chosen.**
2. **Identifiers.** Realistic-format numbers / fake patterns that can never be real ones
   (**chosen**).
3. **Loading.** Python `INSERT`s / `COPY` from generated CSV (**chosen**: faster, and the files
   double as a reproducible artifact).

## Decision

- **Generator** (`datasets/synthetic/generator`; see `datasets/synthetic/README.md`):
  - Deterministic: seeded streams and blake2b-derived UUIDs.
  - Two sizes: `small` (1k patients / 10k encounters) and `full` (50k / 500k).
  - Writes COPY-ready CSV files plus `manifest.json` with per-file SHA-256.
- **Fake identifiers**, enforced by CHECK constraints in migration 0002:
  - MRN `SYN-NNNNNNN`
  - phone `+9200NNNNNNNN` (not dialable)
  - CNIC `0NNNN-NNNNNNN-N` (province code 0 is never issued)
  - addresses at city/area level only
- **Synthetic staff accounts** carry an argon2id hash of no known password, so they can't log
  in.
- **Formulary:** 172 entries in `datasets/formulary/formulary.csv`. It's synthetic and
  unverified; `provenance = 'synthetic_unverified'` is enforced by CHECK.
- **Schema (migration 0002):**
  - `formulary`, `vitals`, `medications` tables
  - encounter complaint and type
  - patient Urdu names, CNIC, city/area
  - numeric reference ranges on `results`; `resulted_at` on orders
- **`clinic.seed_transition` (seed-only path):**
  - SECURITY DEFINER, with **no EXECUTE grant to any service role**: operator only.
  - Refuses to run if any patient is non-synthetic.
  - Each human actor must hold an allowed role; note approvers are the treating clinician.
  - Templates are refused (stage-1 guard).
  - Runs through `artifact_guard` and every CHECK.
  - Sets the approver and a historical timestamp.
  - Writes one hash-chained audit entry per row (`details.seed = true`).
- **Indexes (migration 0003):**
  - phone
  - encounters (patient, started_at DESC)
  - notes (encounter)
  - appointments (slot), (patient)
  - results (patient, code, observed_at)
  - a partial index on open follow-ups by due date
  - the remaining foreign keys on large child tables
- **Scale check** (`eval/scale/run_scale_check.py`): six queries, 1,000 distinct parameters
  each, run as `clinic_app` with prepared statements, after 50 warm-up runs. The script saves
  EXPLAIN ANALYZE output.

## Consequences

- Tests and daily development use `small`: the population fixture loads in about 3 s.
- `full` lives in its own database (`clinic_scale`) so the dev database stays small.
- **The seed path is an extra privileged function.** Its guards are tested
  (`tests/db/test_seed_path.py`). **Resolved in Phase 3 (ADR 0010 §9):** it moved to a separate
  seed profile that is never applied in production; migration 0004 removes it from the
  production chain.
- Container memory: Postgres reaches its 1,536 MiB cgroup cap during the full load. That figure
  is almost entirely page cache (`anon` about 7 MiB afterwards), with `oom_kill` 0. The cap
  holds.
- **Measured once, at the start.** Encounter history has the worst tail: p99 15 ms, max 160 ms,
  probably cold reads because the 2.1 GB database exceeds the page-cache cap. Re-run under the
  concurrent M-02 load in Phase 16.

## Evidence (2026-12-01, `eval/results/scale/`)

- Full generation: 23.2 s. Load (COPY + seed transitions + ANALYZE, one transaction): 161.6 s.
- Database size: 2,115 MiB (`pg_database_size`).
- Audit chain intact: 1,311,172 rows, verified in 5.2 s.

| Query | p50 ms | p95 ms | p99 ms | max ms | Plan |
|---|---|---|---|---|---|
| patient_by_mrn | 0.06 | 0.23 | 0.39 | 1.8 | `patients_mrn_key` |
| patient_by_phone | 0.06 | 0.39 | 0.77 | 1.7 | `patients_phone_idx` |
| encounter_history | 1.35 | 7.73 | 15.1 | 159.9 | `encounters_patient_started_idx` |
| provider_day_schedule | 0.60 | 1.35 | 1.87 | 2.6 | `slots (provider_id, starts_at)` + `appointments_slot_idx` |
| lab_trend | 0.46 | 1.06 | 1.43 | 2.5 | `results_patient_code_observed_idx` |
| overdue_follow_ups | 0.74 | 1.23 | 1.32 | 1.4 | `follow_ups_open_due_idx` (partial) |

All six meet p95 < 50 ms.

Peak memory:

- Postgres: 1,536 MiB, the cgroup cap; page cache included; no OOM
- Valkey: 10 MiB
- Loader process: 341 MiB RSS
- Backend container: 151 MiB of 768 MiB (100 `/health` requests)
