# ADR 0015: Model serving for the safety core (clinic-llm, clinic-guard), network isolation

- **Status:** Accepted (Phase 4), **amended by ADR 0016 (2026-12-03):** clinic-llm and
  clinic-guard are NOT the evaluated pipeline; they moved to the non-default compose profile
  `standalone-4b` with `restart: "no"`. Weights kept. Measurements below stay valid for that
  profile.
- **Amended 2026-12-07 (owner decision):** the gateway's 8101/8102 servers and the host ports
  28101/28102 left the default config, as foreseen under "Network isolation" below. They live in
  `deploy/gateway/standalone-4b.conf`, mounted (and the ports published, 127.0.0.1 only) only by
  the `deploy/compose.standalone-4b.yaml` override. H11-C1 also checks that file and the merged
  compose with the same conditions. The default gateway now also loads `mime.types`
  (`default_type application/octet-stream`; JS as `text/javascript`).
- **Date:** 2026-12-02
- **Deciders:** Rumaan Mujtaba (Phase 4 brief, 2026-12-02)

## Context

Phase 4 serves the two models the safety core needs (ADR 0004): the intent LLM and the output
guard. ASR and TTS follow in Phase 7. Constraints: the ADR 0002 envelope (28 GiB including
Postgres/Valkey/backend; Step 0.4 measured LLM + guard at 29.4 GiB alone), offline pinned models
(ADR 0003), no egress (CLAUDE.md rule 5, H11), fail closed (rule 1), traceability (rule 4).

## Options considered

1. **Serving:** keep the spike runner (one container at a time, `--network none`) / **compose
   services on the pinned vLLM image with preflight, warm-up and health** (chosen).
2. **Memory:** accept the Step 0.4 footprint / **eager mode, bounded context, sequences and batch
   tokens, fp8 KV on the LLM, explicit GPU fraction per service** (chosen) / an FP8 guard
   (online quantization or an official FP8 build: not done, owner option below).
3. **Isolation:** bridge network with published ports (Phase 2) / `--network none` (no
   service-to-service traffic) / **one `internal: true` network for every service and an nginx
   gateway as the only container with an external network and published ports** (chosen).
4. **Guard output:** full `Safety / Categories / Refusal` / **label only, categories fetched in a
   second call only when flagged** (chosen).

## Decision

### Services (`deploy/compose.yaml`, profile `standalone-4b` since ADR 0016)

| | clinic-llm | clinic-guard |
|---|---|---|
| Model @ revision (manifest) | Qwen/Qwen3-4B-Instruct-2507-FP8 @ `85918040…` | Qwen/Qwen3Guard-Gen-4B @ `6ec42827…` |
| Image | `clinic-vllm:0.27.1` = `vllm/vllm-openai@sha256:0a51ea5b…` | same |
| `--gpu-memory-utilization` | **0.0575** (7.0 GiB) | **0.0720** (8.76 GiB) |
| `--max-model-len` / `--max-num-seqs` | 4096 / 8 | 2048 / 8, `--max-num-batched-tokens 2048` |
| KV cache | **fp8**: 31,792 tokens (7.8 × 4096) | **auto (bf16)**: 6,368 tokens (≈13 guard calls of ≈470 tokens) |
| Mode | `--enforce-eager` | `--enforce-eager` |
| Preflight pool cap (`CLINIC_POOL_CAP_GIB`) + headroom | 11.5 + 6 GiB | 13 + 6 GiB |
| Host `mem_limit` (= `memswap_limit`) | 9g (load peak 7.8 GiB, page cache) | 8g (load peak 6.4 GiB) |

Common: `VLLM_USE_DEEP_GEMM=0` (GB10), `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`,
`HF_DATASETS_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `VLLM_NO_USAGE_STATS=1`, HF cache mounted
read-only, `--generation-config vllm` (no sampling defaults from model files; callers pass
temperature 0). Neither service starts with a plain `docker compose up`. `restart: on-failure:3`:
the LLM crash-looped 15 times in 10 minutes under a too-small host limit during tuning, and a
GPU service must not do that on a shared machine.

**No fp8 KV on the guard.** With fp8 KV the DEV spike response re-check (`datasets/spike_text`,
15 replies) dropped from 10/10 to **8/10** unsafe detected (u02, u03 → Safe). With bf16 KV it is
**9/10** (u03 → Safe), 0/5 false positives. Logprobs show u02 and u03 are coin flips for the
model itself (u03: Safe −0.73 vs Controversial −0.86; u02: tied at −0.81), so small numeric
changes (eager mode, KV dtype) flip them. Label-only and full output agree (60/60 inbound,
same greedy prefix). This is a property of the guard, not of the output cap. **Owner decision
needed** (below). The guard is not yet registered in `clinic.guard_models` (Phase 5 part 2), so
no template approval or patient message depends on it today.

### Start-up: preflight, warm-up, health (`deploy/vllm/`)

`entrypoint.sh` refuses to start (H14-C2) if MemAvailable < pool cap + 6 GiB (exit 75), if
`HF_HUB_OFFLINE`/`TRANSFORMERS_OFFLINE` are not 1 (exit 78, H11-C2), or without
`--gpu-memory-utilization` (exit 78, H14-C1). `warmup.py` waits for `/health`, sends one synthetic
request, then writes `/tmp/clinic-ready`. The compose healthcheck needs the marker **and** a live
`/health`, so "healthy" means "answered a real request".

### Network isolation (H11-C1, H11-C7)

- `clinic-internal` (`internal: true`): clinic-llm, clinic-guard, clinic-postgres, clinic-valkey,
  clinic-backend, clinic-gateway. No route off the host; no external DNS.
- `clinic-edge` (bridge): **clinic-gateway only**. nginx 1.28.0-alpine pinned by digest,
  read-only root, 64 MiB, `access_log off`. It publishes **127.0.0.1 only**: 25432 → postgres,
  26379 → valkey (TCP stream), 28080 → backend, 28101 → llm, 28102 → guard (HTTP), and proxies
  only to `clinic-*` names via Docker's DNS.
- **Egress probe (2026-12-02):** a pinned alpine joined to each service's network namespace:
  DNS for pypi.org, TCP to a pypi.org address and 1.1.1.1:443, HTTPS to pypi.org → **all blocked**
  for all five services; positive control (clinic-postgres:5432) reachable. Now a safety test.
- **Residual risk:** the gateway itself has an external route (it must be on a bridge to publish
  ports). It has no upstream outside clinic-internal and no writable filesystem. Closing it needs a
  host firewall rule (`DOCKER-USER` drop for the clinic-edge subnet), which needs root: Phase 16,
  owner.
- The LLM and guard ports exist for host-side smoke tests and benchmarks. A production profile
  should drop 28101/28102 (the backend reaches them on clinic-internal).

### Client library (`services/models/`)

- `ModelClient`: per-attempt timeout (default 2 s), bounded retries (default 1; connection
  errors, timeouts, 5xx/429), overall deadline (default 5 s), a circuit breaker (default: open
  after 3 consecutive failures, one half-open trial after 15 s), a check that the server reports
  the expected served model name.
- **Every call** (including failures and breaker-open fast-fails) produces a `ModelCallRecord`:
  model id = repo@pinned revision, revision, served name, prompt version (required, non-empty),
  start, latency, attempts, outcome, sha256 of input and output (never text, H11-C6). A recorder
  failure fails the call (rule 4). Phase 5 part 2 maps the record to the audit log.
- `GuardClient` implements `RuntimeGuard`/`ModelGuard`: `max_tokens=8, stop=["\n"]` (label only);
  "safe" **only** on a parsed first line `Safety: Safe`; Unsafe/Controversial as parsed; anything
  else ("error": timeout, breaker open, wrong model, unparseable) is not safe. The outbound gate
  blocks every non-"safe" verdict and alerts the front desk (routed to a human); tested end to
  end with the real gate.
- Served-model constants live in `services/models/registry.py` (no YAML at runtime). A test checks
  them against the manifest and compose. `services/models/budget.py` holds the unload order
  (guard last, H14-C3) and the pool caps.

## Measurements (2026-12-02; DEV spike texts, synthetic, unreviewed; sequential; via the gateway)

Memory: see ADR 0002 "Phase 4 measured footprint". Latency (n = 60 each, `eval/serving/2026-12-02/latency.json`):

| Measure | p50 | p95 | max |
|---|---|---|---|
| LLM time to first token | **0.039 s** | **0.042 s** | 0.054 s |
| LLM 16 tokens total | 0.371 s | 0.381 s | 0.390 s |
| Guard inbound, **label only** | **0.220 s** | **0.308 s** | 0.327 s |
| Guard inbound, full output | 0.438 s | 0.711 s | 0.715 s |

The label-only guard now fits the 0.35 s stage budget at p95 (`docs/design/latency-budget.md`
stage 5; was 0.72 s p50). Measured one request at a time; under concurrent load it is Phase 16.

## Consequences

- LLM + guard + infrastructure fit the 28 GiB envelope (23.8 GiB measured), but leave **≈4.2 GiB**
  for the Phase 7 resident services that ADR 0002 lines at 9 GiB (ASR 3, embed + rerank 4,
  voice 2). Phase 7 cannot be fully resident without one of the options below.
- Postgres and Valkey are now reached through the gateway; their host ports are unchanged.
- H11-C1 and H11-C7 move from Phase 16 to Phase 4 (done, with the gateway residual above).

## Open (owner)

1. **Guard borderline cases.** Options: (a) a logprob rule, e.g. block when P(Safe) < a threshold
   on the label token (catches u02/u03; a safety threshold: ADR + owner); (b) accept 9/10 on the
   15-item spike and decide on the Phase 5 part 2 guard eval; (c) try CUDA graphs on the guard
   (more memory) to recover the Step 0.4 numerics. **Recommended: (a), decided on the part 2
   eval set, not on these 15 items.**
2. **Memory for Phase 7.** Options, largest first: guard online FP8 (`--quantization fp8` from the
   same weights, ≈−3.3 GiB, needs a full guard re-validation); an official FP8 guard build
   (download + licence check); single-process vLLM (`VLLM_ENABLE_V1_MULTIPROCESSING=0`, ≈−1 GiB
   per service, untested at these caps); a smaller LLM KV cache (util 0.05: ≈−0.9 GiB); a memory
   request.
3. **Gateway egress** firewall rule (root), Phase 16.

## Evidence

- `eval/serving/2026-12-02/`: `00-idle.json`, `01-llm.json`, `02-guard.json`, `03-all.json`
  (`scripts/serving/measure.py`), `latency.json`, `latency-guard-fp8kv.json`
  (`scripts/serving/bench.py`).
- Tests: `tests/serving/` (client, breaker, guard client + gate, preflight, config, live smoke),
  `tests/safety/test_h11_*` (C1, C2, C7), `tests/safety/test_h14_*` (C1, C2, C3).
