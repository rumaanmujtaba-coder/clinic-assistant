# ADR 0002: GPU / unified-memory budget

- **Status:** Declared; owner notified
- **Amended by ADR 0016 (2026-12-03):** option 2 (call the other team's services) is **reversed** by the owner: the evaluated pipeline uses the shared qwen3-30b, qwen-embed and qwen-rerank on this machine (synthetic data only). Our resident lines shrink to ASR, TTS/VAD and infrastructure. The H14-C1 per-service cap (≤ 0.12) blocks a standalone 30B (ADR 0016 §6, owner decision).
- **Amended 2026-12-07 (Phase 7 part 1, ADR 0025, owner brief):** re-survey; speech pool lines
  ASR 3 → 4 GiB and TTS/VAD 2 → 4 GiB (GPU caps unchanged). See "Phase 7 speech" below.
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba (caps to be adjusted after the Step 0.4 measurements)

## Context

The DGX Spark has 128 GB of unified memory, of which 121.7 GiB is visible to the OS. CPU and GPU
share it. **Everything we run counts against the same pool:** model servers, Postgres, Redis, the
backend and the frontends. The machine is shared with other teams, and their workloads are
already running.

### Survey (2026-12-01, read-only)

| Measure | Value |
|---|---|
| Visible unified memory | 121.7 GiB |
| Used | 86.5 GiB |
| Available (MemAvailable, incl. reclaimable page cache) | **35.2 GiB** |
| Free (excluding cache) | 9.2 GiB |
| Swap used | **12.7 of 16 GiB** (8.4 GiB on 2026-11-30), so the machine is already under pressure |
| GPU allocations by other tenants (`nvidia-smi`) | 68.2 GiB |

Other tenants' largest consumers:

| Workload | GPU memory |
|---|---|
| `qwen3-30b` container (vLLM, `Qwen3-30B-A3B-Instruct-2507-FP8`, LAN-exposed on :8103) | 37.2 GiB |
| `kainat-whisper` (vLLM whisper-large-v3, `--gpu-memory-utilization 0.08`) | 10.0 GiB |
| Two small vLLM engines (likely `qwen-embed` / `qwen-rerank`) | 5.2 + 5.8 GiB |
| `speech_voice_platform` (host process) | 6.7 GiB |
| `mip-speech-service` | 4.5 GiB |
| Host-side containers of the `kainat-*`, `mip-*` and `aiops-*` stacks | about 10 GiB in total |

**Key observation for enforcement.** `docker stats` reports the `qwen3-30b` container at 1.18 GiB,
while its vLLM EngineCore holds 37.2 GiB. **GPU allocations are not charged to the container
memory cgroup**, so container memory limits alone cannot cap GPU memory.

Realistically free for us: 35.2 GiB available minus at least 6 GiB of headroom, which is about
29 GiB.

## Options considered

1. **The original target of about 77–80 GiB**, with the 30B LLM resident (about 45 GiB). This
   doesn't fit: it needs about 50 GiB released by other tenants.
2. **Call the other team's running `qwen3-30b` service. Rejected.**
   - It's another team's service on a floating image (`vllm/vllm-openai`), so it can't be pinned
     (ADR 0003).
   - Its configuration, revision and lifetime are outside our control.
   - Prompts containing PHI could reach that team's logging pipeline (`aiops` Alloy/Loki is
     running on the host).
   - Our audit trail (CLAUDE.md rule 4) couldn't vouch for which model produced an output.
3. **A declared "Now" envelope of about 28 GiB with smaller models** (chosen). The 30B LLM becomes
   an upgrade path.

## Decision

### Declared envelope: 28 GiB, at least 6 GiB headroom, no swap growth

| Service | Model (manifest) | Cap (GiB) | Enforcement | Residency |
|---|---|---|---|---|
| LLM incl. KV cache | Qwen3-8B-FP8 or Qwen3-4B-Instruct-2507 (chosen in ADR 0004) | **13** | vLLM `--gpu-memory-utilization 0.106` + bounded `--max-model-len` / `--max-num-seqs` | resident |
| Guard (output guard) | Qwen3Guard-Gen-0.6B | **2** | vLLM `--gpu-memory-utilization 0.016` + bounded context and sequences | resident, **last to unload** |
| ASR | whisper-large-v3-turbo + awaaz Urdu adapter | **3** | `torch.cuda.set_per_process_memory_fraction` (or a vLLM fraction if served by vLLM) | resident |
| Embed + rerank | bge-m3 + bge-reranker-v2-m3 | **4** | per-process memory fraction | resident |
| TTS / VAD / turn detection / diarization | Kokoro-82M, Silero VAD, smart-turn-v2, pyannote community-1 | **2** | per-process memory fraction | resident |
| Postgres / Redis / backend / frontends | (none) | **4** | container `mem_limit` (host memory) | resident |
| **Total** | | **28** | | |

The vLLM fraction is computed as `cap_GiB / 121.7`, because vLLM takes `--gpu-memory-utilization`
as a fraction of **total** device memory, not of our budget.

**On demand only.** These run outside the resident envelope, and only when the preflight check
passes:
- whisper-large-v3 batch transcription (for notes)
- the document vision model (Phase 10, not yet chosen)

They start only if MemAvailable is at least their cap plus 6 GiB of headroom, and they are stopped
when their job finishes.

**Upgrade path: Qwen3-30B-A3B-Instruct-2507-FP8** (about 45 GiB incl. KV cache). This happens
**only if the owner arranges for about 50 GiB to be freed** by other tenants. It needs a revised
ADR and a fresh survey.

### Enforcement

1. **vLLM services** use `--gpu-memory-utilization = cap / 121.7`, plus `--max-model-len` and
   `--max-num-seqs` so the KV cache can't grow past the cap.
2. **Other PyTorch services** call `torch.cuda.set_per_process_memory_fraction(cap / total)` at
   process start.
3. **Containers** get `mem_limit` for host-side memory. This doesn't cover GPU allocations (see the
   survey).
4. **Startup preflight.** Every model service refuses to start if `MemAvailable < cap + 6 GiB`, and
   logs why.
5. **Review rule.** A compose service without an explicit cap is a failing review.

### Priority under pressure (unload first → last)

1. Document vision (on demand)
2. whisper-large-v3 batch (on demand)
3. LLM staff features (notes, Q&A, summaries)
4. Embed + rerank
5. TTS and voice extras (diarization, turn detection)
6. **Output guard and red-flag classifier, last.** If they can't run, patient-facing AI messaging
   stops rather than going out unguarded (CLAUDE.md rules 1 and 2).

**The front desk is never unreachable** (hard requirement). When patient-facing AI messaging stops,
the non-AI front-desk paths MUST keep working: web booking, DTMF menu, transfer to a human, and the
callback queue. They MUST NOT depend on any GPU service.

### Monitoring

- **Now:** sample these every minute:
  - `nvidia-smi --query-compute-apps=pid,process_name,used_memory`
  - `/proc/meminfo` (MemAvailable, SwapFree)
  - each service's own allocation
- **Alerts:**
  - MemAvailable < 8 GiB
  - swap use growing over 15 minutes
  - any service above 95 % of its cap
- **Phase 13:** our own exporter and dashboard. We don't depend on other teams' Prometheus/Grafana.
  **Partially delivered (2026-12-08, ADR 0028):** the admin dashboard shows memory against these
  budget lines with on-page alerts (< 8 GiB headroom); no exporter and no alert delivery yet.
- Re-survey before Phase 4 (model serving) and before any cap change.

## Measured footprint (Step 0.4, 2026-12-01)

The declared envelope **stays at 28 GiB**. The spike measurements show that the per-service lines
don't hold as configured:

| Service (vLLM 0.27.1) | Cap set | GPU allocation (`nvidia-smi`) | Taken from the pool (MemAvailable drop) |
|---|---|---|---|
| LLM Qwen3-4B-Instruct-2507-FP8 (selected) | 13 GiB | 11.7 GiB | **16.1 GiB** |
| Guard Qwen3Guard-Gen-4B (selected) | 10 GiB | 9.7 GiB | **13.3 GiB** |
| Guard Qwen3Guard-Gen-0.6B (rejected) | 2 GiB | 2.6 GiB | **6.1 GiB** |

- **Each vLLM server takes about 3.5–4 GiB beyond its GPU cap**: the API server process, Python,
  compile workers and the CUDA context's host side. On unified memory, that comes out of the same
  pool. `--gpu-memory-utilization` doesn't bound it.
- **The LLM's measured footprint is 16 GiB** against a 13 GiB line.
- With the selected 4B guard, LLM + guard alone come to about **29.4 GiB**, already more than the
  28 GiB envelope.
- **Swap grew** from 11.78 to 12.53 GiB during one LLM run, against the "no swap growth" rule. The
  cause is unconfirmed: it could have been our server or another tenant.
- Two quick attempts to cut the overhead at the 2 GiB guard cap failed to start: single-process
  mode (`VLLM_ENABLE_V1_MULTIPROCESSING=0`) left only 0.06 GiB for KV cache, and the eager-mode
  attempt wasn't diagnosed within the time box.

### Phase 4 tuning to fit

Apply these, then re-measure the pool footprint of every resident service together:

1. `--enforce-eager` (no torch.compile workers, no CUDA graphs)
2. `--kv-cache-dtype fp8`
3. `--max-model-len 4096` (or lower where the task allows)
4. A lower `--max-num-seqs`, sized to the measured concurrency
5. An **FP8 guard**, if an official build exists (needs a licence check and a download decision)
6. **CPU-side inference for small models** (VAD, turn detection, possibly embeddings and
   reranking) where it avoids a CUDA context

**Owner decision (2026-12-01): no request for more memory for now.** We work within available
memory and raise a request only if it's truly necessary, after Phase 4 tuning has been measured.
Until the tuned services fit, the selected services can't all be resident at once. Development
and testing run one component at a time under the preflight check.

## Phase 4 measured footprint (2026-12-02, ADR 0015)

Footprint = GPU allocation (`nvidia-smi` compute apps of the container's PIDs) + the container
cgroup's anon + shmem (host-side process memory). Page cache is excluded (reclaimable).
Cross-check: the MemAvailable drop on start. Everything running together, steady state.

| Service | Config | Before (Step 0.4): GPU / pool | **After (Phase 4): GPU + host = footprint** | MemAvailable drop on start | ADR 0002 line |
|---|---|---|---|---|---|
| clinic-llm (Qwen3-4B-Instruct-2507-FP8) | util 0.0575, eager, fp8 KV, len 4096, seqs 8 | 11.7 / 16.1 GiB | 7.48 + 3.53 = **11.0 GiB** | 11.06 GiB | 13 |
| clinic-guard (Qwen3Guard-Gen-4B) | util 0.072, eager, bf16 KV, len 2048, seqs 8, batch 2048 | 9.7 / 13.3 GiB | 8.98 + 3.64 = **12.62 GiB** | 12.77 GiB | 2 |
| clinic-postgres | 1536m limit | 0.18 | **0.14 GiB** | | 4 (infra) |
| clinic-valkey | 256m | 0.01 | **0.00 GiB** | | |
| clinic-backend | 768m | 0.15 | **0.07 GiB** | | |
| clinic-gateway (nginx) | 64m | (new) | **0.00 GiB** | | |
| **Total** | | **29.4 + infra** | **23.83 GiB** | | **28** |

- **Fits the 28 GiB envelope** with ≈4.2 GiB left. The guard is still 10.6 GiB over its 2 GiB
  line, and the remainder is less than the 9 GiB of lines for ASR, embed + rerank and voice
  (Phase 7). Options are listed in ADR 0015 "Open (owner)". No memory request has been made.
- The host-side overhead per vLLM server is still ≈3.5–3.6 GiB (API server + engine core
  processes). `--enforce-eager` removed the compile workers. The LLM's GPU share fell from 11.7
  to 7.5 GiB (bounded fraction, fp8 KV).
- **Swap:** no growth on any of our starts (+0.00 GiB each). The machine's swap use moved
  15.36 → 11.65 GiB during the session because of other tenants. MemAvailable: 37.26 GiB idle →
  26.03 GiB with everything running (≥ 6 GiB headroom held).
- Host `mem_limit` must cover the weight-loading peak (page cache): the LLM crash-looped at 6g
  (engine core killed during load, 15 restarts in 10 min) before it was measured. Limits are now
  9g / 8g against measured load peaks of 7.8 / 6.4 GiB.

## Phase 7 speech: re-survey and speech lines (2026-12-07, ADR 0025)

### Survey (2026-12-07 11:49, read-only, before starting anything)

| Measure | 2026-12-01 | **2026-12-07** |
|---|---|---|
| MemAvailable | 35.2 GiB | **106.8 GiB** |
| Free (excl. cache) | 9.2 GiB | 72.7 GiB |
| Swap used | 12.7 of 16 GiB | **0.01 of 16 GiB** |
| GPU held by other tenants | 68.2 GiB | **4.0 GiB** (`mip-speech-service`, one process) |

The other team's qwen3-30b, embed/rerank engines and `kainat-whisper` are no longer on DGX-3
(moved to DGX-4, ADR 0020). Still running here: the `kainat-*`, `mip-*` (two mip workers and
mip-redis unhealthy/restarting at survey time, not ours) and `aiops-*` stacks. **This is a
snapshot, not an allocation:** other teams can return. The declared envelope stays 28 GiB and
every start still needs MemAvailable ≥ line + 6 GiB.

### Speech lines (measured with both running, steady state, `scripts.serving.measure`)

| Service | GPU cap (`--gpu-memory-utilization`) | GPU measured (`nvidia-smi`) | Allocator peak reserved | Host (anon + shmem) | **Pool footprint** | MemAvailable drop on start | Old line | **New line** | Host `mem_limit` |
|---|---|---|---|---|---|---|---|---|---|
| clinic-asr | 0.0247 (3.0 GiB) | 2.05 GiB | 1.81 GiB | 1.38 GiB | **3.43 GiB** | 3.49 GiB | 3 | **4** | 3g (peak 2.07 GiB) |
| clinic-tts (+ G2P worker) | 0.0165 (2.0 GiB) | 1.00 GiB | 0.77 GiB | 2.22 GiB | **3.22 GiB** | 3.58 GiB | 2 | **4** | 3g (peak 2.36 GiB) |

- The GPU figure includes the CUDA context (≈0.25 GiB), which the PyTorch fraction does not
  bound; the allocator stayed well inside its cap (live test asserts peak reserved ≤ cap).
- No swap growth on either start (swap used 0.01 GiB before and after).
- Shared-profile resident set today: ASR + TTS + infrastructure lines = 4 + 4 + 4 = **12 GiB**
  declared (≈7.1 GiB measured). Adding the standalone 4B pair (off by default) would make
  ≈30.7 GiB measured, **above the 28 GiB envelope**: not all can be resident together under this
  declaration.

## Consequences

- The 30B LLM is off the table for now. LLM quality must come from an 8B or 4B model plus tight
  prompting and structured output. Step 0.4 measures whether that's acceptable.
- The output guard gets only 2 GiB. If Qwen3Guard-Gen-0.6B isn't good enough, moving to the 4B
  guard costs about 8 GiB more and needs a budget change. That's an owner decision.
- Everything must be stopped cleanly. A leaked dev server breaks the envelope for everyone.
- Caps are provisional until the Step 0.4 measurements. Any change to a number is an owner
  decision (CLAUDE.md rule 13).

## Evidence

- Survey commands (2026-12-01):
  - `free -b`
  - `grep -E 'Mem|Swap' /proc/meminfo`
  - `nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv`
  - `docker ps -a`
  - `docker stats --no-stream`
  - `ps -eo pid,user,rss,comm,args --sort=-rss`
- ADR 0001 (2026-11-30 capture): 68 GiB GPU held by other tenants, 26 GiB available, 8.4 GiB swap.
- Step 0.4 spike measurements: `eval/spikes/results/` and ADR 0004.
