# ADR 0002: GPU / unified-memory budget

- **Status:** Proposed. **Numbers are TODO (owner: Rumaan)**
- **Date:** 2026-11-30
- **Deciders:** Rumaan Mujtaba

## Context

The DGX Spark has 128 GB of unified memory (121 GiB visible to the OS), and CPU and GPU share it.
The machine is **shared with other projects**. At capture time (ADR 0001), other tenants' GPU
processes held about 68 GiB, only about 26 GiB was available, and swap was already in use. A
service that claims "all" GPU memory would starve both the other tenants and our own services.
CLAUDE.md rule 11 requires every service to stay within this budget.

## Options considered

1. **Fixed per-service caps** set in this ADR and enforced through each runtime's memory flag.
2. Dynamic loading and unloading of models on demand.
3. One large shared model serving every task.

TODO (owner: Rumaan): fill in pros and cons once the model feasibility checks (Phase 0.4) are done.

## Decision

### Total pool

| Item | GiB |
|---|---|
| Physical unified memory visible to the OS | 121 |
| Reserved for other tenants | **TODO** |
| Reserved for OS, Docker, Postgres/pgvector, Redis and app processes | **TODO** |
| Headroom (no swap under normal load) | **TODO** |
| **Clinic Assistant GPU budget** | **TODO** |

### Per-service allocation

| Service | Model (see licences.md) | Weights (GiB) | KV cache / activations (GiB) | Hard cap (flag + value) | Max concurrency | Always loaded? |
|---|---|---|---|---|---|---|
| LLM (chat / notes / Q&A) | TODO | TODO | TODO | `--gpu-memory-utilization` TODO | TODO | TODO |
| ASR (speech-to-text) | TODO | TODO | TODO | TODO | TODO | TODO |
| TTS (text-to-speech) | TODO | TODO | TODO | TODO | TODO | TODO |
| Embeddings | TODO | TODO | TODO | TODO | TODO | TODO |
| Red-flag / guard classifier | TODO | TODO | TODO | TODO | TODO | TODO (must be always on) |
| OCR / document extraction | TODO | TODO | TODO | TODO | TODO | TODO |
| **Total** | | | | **TODO, at most the budget above** | | |

## Enforcement

- Every GPU service declares its cap in `deploy/` compose files. A service with no cap is a
  failing review.
- vLLM: `--gpu-memory-utilization` is a fraction of the **whole** GPU, not of our budget. It MUST
  be computed from this table (TODO: formula and values).
- Other runtimes: TODO (for example a per-process memory fraction, or container memory limits).
- Startup check: TODO (for example refuse to start if free memory < cap + headroom).
- Monitoring: TODO (Phase 13, admin and observability).

## When the budget is exceeded

TODO (owner: Rumaan). Decide the order: which services degrade or unload first. Safety-critical
services (the red-flag classifier and the output guard) are last to go. If they can't run, patient
messaging stops rather than running unguarded (CLAUDE.md rules 1 and 2).

**The front desk is never unreachable** (hard requirement). When patient-facing AI messaging
stops, the non-AI front-desk paths MUST keep working: web booking, DTMF menu, transfer to a
human, and the callback queue.

## Consequences

TODO once the numbers are set.

## Evidence

- ADR 0001: capture of 2026-11-30, about 26 GiB available and about 68 GiB held by other
  tenants.
- TODO: measured peak memory per service, from the Phase 0.4 feasibility checks.
