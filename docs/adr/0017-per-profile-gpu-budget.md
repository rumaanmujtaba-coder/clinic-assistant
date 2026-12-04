# ADR 0017: Per-profile GPU budgets (shared machine vs dedicated standalone Spark)

- **Status:** Accepted (owner decision, 2026-12-03). Amends ADR 0002 (the envelope now applies per
  deployment profile) and ADR 0016 §6 (the standalone 30B is unblocked for dedicated hosts).
- **Date:** 2026-12-03
- **Deciders:** Rumaan Mujtaba

## Context

ADR 0016 §6 found that the standalone 30B (`clinic-chat`, `--gpu-memory-utilization 0.30`) could
not exist in `deploy/compose.yaml`: the H14-C1 safety test caps every GPU service at 0.12
(≈14.6 GiB), and the 30B FP8 weights alone are ≈29 GiB. That cap was written for **this shared
machine** (spark-214e), where other teams hold most of the memory. The standalone profile exists
for a **cold deploy on a fresh, dedicated Spark**, where 0.30 is reasonable.

Owner decision: **do not loosen H14-C1 for this machine.** Declare one budget per profile and check
each profile against its own; the shared profile's thresholds stay exactly as they are.

## Options considered

1. **Raise the H14-C1 cap for everyone.** Rejected (owner): it would allow a 36 GiB service on
   the shared machine.
2. **Keep the 30B out of compose, in a separate file.** Rejected: it hides a GPU service from the
   review and test that rule 11 requires.
3. **Per-profile budgets, checked per profile, standalone refused on a shared host** (chosen).

## Decision

### Budgets (`services/models/budget.py`)

| Profile | Applies to | Max `--gpu-memory-utilization` per service | Max sum over the profile | Declared envelope |
|---|---|---|---|---|
| **shared** | spark-214e: default services, `app`, `standalone-4b` | **0.12** (unchanged, ADR 0002/0015) | 0.13 (llm 0.0575 + guard 0.072) | 28 GiB (ADR 0002) |
| **standalone** | a fresh, dedicated Spark only | 0.32 | 0.40 | 80 GiB of 121.7 GiB visible |

Standalone services as configured: clinic-chat 0.30 (36.5 GiB GPU, pool line 40 GiB),
clinic-embed 0.03, clinic-rerank 0.03 (3.65 GiB each, pool line 7.5 GiB each): sum 0.36 ≤ 0.40.
Add ASR, TTS and infrastructure from ADR 0002 (≈9 GiB) and the vLLM host overhead (≈3.5 GiB per
server): ≈67 GiB, inside the 80 GiB envelope with ≥ 40 GiB headroom on a dedicated machine.
**None of these numbers is measured**; the first start on a dedicated host measures them
(`scripts.serving.measure`) and this ADR is updated.

### Enforcement

1. **H14-C1** (`tests/safety/test_h14_memory_exhaustion.py`) checks each GPU service against the
   budget of its profile (`budget_for()`), and **still asserts the literal 0.12** for every
   non-standalone service and `SHARED_BUDGET.max_util_per_service == 0.12`. The standalone sum
   must stay ≤ 0.40. Changed on the owner's explicit instruction (rule 7 exception recorded here);
   the shared thresholds are unchanged.
2. **Dedicated host only.** Every standalone service sets `CLINIC_REQUIRE_DEDICATED=1`; the vLLM
   entrypoint refuses to start (exit 78) unless the operator sets `CLINIC_DEDICATED_HOST=1`
   (default `0` in compose; tested in `tests/serving/test_preflight.py`). The MemAvailable
   preflight still applies (30B: 40 + 6 GiB).
3. Compose profile `standalone`, `restart: "no"`; a plain `docker compose up` never starts it.

## Consequences

- The cold-deploy bundle can now carry the full evaluated model set (30B + embed + rerank).
- On spark-214e nothing changes: the shared budget and its test thresholds are as before, and the
  standalone services refuse to start here.
- Revisit after the first measured start on a dedicated Spark.

## Evidence

- `docker compose -f deploy/compose.yaml --profile standalone config` (valid; not started).
- Tests: `tests/safety/test_h14_memory_exhaustion.py`, `tests/serving/test_serving_config.py`,
  `tests/serving/test_shared_endpoints.py`, `tests/serving/test_preflight.py`.
