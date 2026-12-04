# ADR 0016: The evaluated pipeline uses the shared model services on spark-214e

- **Status:** Accepted (owner decision, 2026-12-03). **Amends** ADR 0002 (envelope, option 2
  reversed), ADR 0004 (LLM and guard selection) and ADR 0006 (model serving row); amends ADR 0015
  (clinic-llm / clinic-guard are not the evaluated pipeline). Owner decisions 2026-12-03 (second
  round): §9 guard = B + A at approval (A owner-gated each time); §5 networking = option (b),
  implemented 2026-12-04 under a narrow owner-approved H11-C1 exception; §6 standalone
  30B via per-profile budgets (ADR 0017); §8 `--max-num-seqs 4` recorded as a known constraint.
- **Amended by ADR 0020 (owner, 2026-12-04):** the three shared services moved to **DGX-4
  (spark-b969)**; §1/§2/§3/§5/§8 below describe DGX-3 as it was. Current endpoints, pins (vLLM
  `0.23.1rc1.dev1067+g487dfb341`, DGX-4 roots), egress upstreams (DGX-4 :8103/8105/8106 only)
  and latency: ADR 0020. Open deviation from "One DGX Spark" (ADR 0020 §7).
- **Date:** 2026-12-03
- **Deciders:** Rumaan Mujtaba

## Context

The brief says "One DGX Spark. Shared." Our own 4B models (ADR 0004/0015) used 23.6 GiB of a
28 GiB envelope and left no room for ASR, embeddings and voice. Another team on this machine
(spark-214e, DGX-3) runs Qwen3-30B-A3B-Instruct-2507-FP8, Qwen3-Embedding-0.6B and
Qwen3-Reranker-0.6B and **agreed to share them**. ADR 0002 option 2 had rejected exactly this
(no pinning, their logging, no audit vouching). The owner reverses that rejection with the
controls below.

Applicable rules: 1 (fail closed), 2 (red flags: rules ∪ classifier), 4 (traceability), 5 (no
PHI off the premises, licensed models), 7/8 (no test split), 11 (GPU budget), 13.

## Options considered

1. **Own 4B LLM + 4B guard** (ADR 0015). Fits only without Phase 7; weaker model. Now the
   non-default `standalone-4b` profile.
2. **The other team's shared services on this machine** (chosen, owner). A stronger chat model
   and embed/rerank with no memory cost to us; but a dependency we do not control (H18) and one
   model doing intent and safety (H19).
3. **Models on the other Sparks** (`docs/design/model-services-inventory.md`). Rejected for the
   evaluated pipeline: breaks the one-Spark constraint. Reference / development only.

## Decision

### §1 What runs where

| Function | Service | Owner |
|---|---|---|
| Chat LLM: intent, red-flag classifier, safety classifier, staff features | `qwen3-30b` (shared) | other team |
| Embeddings / reranking (clinician Q&A, FAQ) | `qwen-embed`, `qwen-rerank` (shared) | other team |
| ASR (whisper-large-v3-turbo + Urdu adapter), TTS (Kokoro), VAD (Silero, Phase 7) | ours, resident | us |
| Postgres, Valkey, backend, gateway | ours, resident | us |
| clinic-llm, clinic-guard (4B) | profile `standalone-4b`, off, **not used in the pipeline** | us |

**Shared endpoints are acceptable only because all data is synthetic** (CLAUDE.md rule 6).
Prompts reach a service whose logging we do not control. **A production deployment requires
clinic-controlled instances** (§6, H18-C4).

### §2 Discovered endpoints (2026-12-03, read-only GETs; nothing on their side was changed)

| Service | Container (image) | Listens on | `/v1/models` id | root | `/version` | Config (`docker inspect`) |
|---|---|---|---|---|---|---|
| chat | `qwen3-30b` (`vllm/vllm-openai`, untagged, image id `sha256:2c211a12…`) | **10.170.1.132:8103** and 127.0.0.1:8103 | `qwen-chat` | `Qwen/Qwen3-30B-A3B-Instruct-2507-FP8` | **0.27.1** | `--max-model-len 16384 --max-num-seqs 4 --gpu-memory-utilization 0.30`, hermes tool parser, no `--revision`, `restart: unless-stopped` |
| embed | `qwen-embed` (`vllm/vllm-openai:latest`, same image id) | **127.0.0.1:8105 only** (bridge 172.17.0.2:8000) | `qwen-embed` | `/models/Qwen3-Embedding-0.6B` | **0.27.1** | `--runner pooling --max-model-len 8192 --gpu-memory-utilization 0.06` |
| rerank | `qwen-rerank` (same) | **127.0.0.1:8106 only** (bridge 172.17.0.3:8000) | `qwen-rerank` | `/models/Qwen3-Reranker-0.6B` | **0.27.1** | pooling, Qwen3 reranker `--hf-overrides`, chat template from the model dir, len 8192, util 0.06 |

- The image id `sha256:2c211a12…` is the **same image** as our `clinic-vllm:0.27.1`
  (`vllm/vllm-openai@sha256:0a51ea5b…`).
- Weights: the chat model serves from the shared HF cache, whose only snapshot is our manifest
  pin `5a5a7763…` (verify 13/13). Embed/rerank serve from a directory outside the HF cache whose
  files match our lock hashes (12/12, 14/14; checked 2026-12-02).
- All three are Apache-2.0 and listed in `docs/licences.md`. Manifest status stays `candidate`:
  we do not load them ourselves on this machine (`selected` would make `fetch --verify-only` fail
  on the not-yet-downloaded 0.6B models).

### §3 Version pinning (`services/models/shared.py`)

- `EndpointMonitor` checks each endpoint **at startup and every 180 s**: `/v1/models` must list
  exactly one model with the expected id and root, and `/version` must equal `0.27.1`. Any
  mismatch or fetch failure → **UNAVAILABLE**; it becomes available again only when a later
  check passes.
- `SharedModelClient`: while UNAVAILABLE a call fails at once (record outcome
  `endpoint_unavailable`, no request sent). The reply's `model` field must still equal the served
  id (a wrong model behind the port is a fault).
- **Every call** (success, failure, fast-fail) produces a `ModelCallRecord` with the endpoint
  URL, the served model id and the vLLM version observed by the last check, besides model id @
  manifest revision, prompt version and hashes (rule 4; H18-C2).
- URLs come from `LLM_URL` / `EMBED_URL` / `RERANK_URL` (deploy/.env); defaults are the
  host-loopback ports.

### §4 Degradation (design-doc §8 rows "LLM down" and "Embed/rerank down", made concrete)

`capabilities()` combines the identity check and the circuit breaker (per endpoint: timeout 2 s,
1 retry, 5 s deadline, open after 3 failures, half-open after 15 s; ADR 0015 client):

- **Chat down** (unavailable or breaker open): LLM features off with the notice "AI assistance is
  temporarily unavailable…"; intent and red-flag classifier off, so free text counts as a red
  flag and goes to staff (rule 2). **Red-flag rules, web booking, keypad (DTMF) menu, callback
  queue and transfer to a human stay on**: none depends on a model endpoint.
- **Patient-facing non-template output: always blocked** in this pipeline (no runtime model
  guard on patient text yet; ADR 0013 gate). It does not depend on the chat endpoint being up.
- **Embed or rerank down**: clinician Q&A shows "Search unavailable"; patient FAQ falls back to
  Postgres full-text (design-doc §8).

### §5 Networking (owner decision: option B, implemented 2026-12-04 under a narrow H11-C1 exception)

Our services sit on `clinic-internal` (`internal: true`, no route out). The chat service is on the
LAN IP; embed/rerank publish **only on host loopback**, which no container on
`clinic-internal` can reach. Docker refuses network aliases on the default `bridge`, so the
draft `deploy/egress/nginx.conf.template` (fixed-upstream reverse proxy) cannot simply join it.

| Option | What it needs | Isolation |
|---|---|---|
| **A. Other team also publishes embed/rerank on 10.170.1.132** (like chat), and our `clinic-egress` proxy (on `clinic-internal` + a dedicated egress bridge) forwards only to 10.170.1.132:8103/8105/8106 | A config change and container restart **by the other team** (their decision); no root for us | Good inside our stack: only the egress container has a route out, and it forwards to three fixed ports. But embed/rerank become reachable from the LAN for everyone (their exposure grows), and the egress bridge itself can reach any LAN host until a firewall rule exists |
| **B. Host-networked egress proxy bound only to the Docker gateway address of a dedicated `clinic-egress-net` bridge**, forwarding only to 127.0.0.1:8103/8105/8106 | Nothing from the other team; no root (a `network_mode: host` container binding one address); must start after the bridge exists | Good: listens on one address that only our bridge sees; three fixed upstreams; nothing else reachable through it. But a host-network container shares the host's stack (it *could* reach anything if its config were wrong), and other containers on that bridge could reach it |
| **C. Host firewall rules** (`DOCKER-USER`: allow `clinic-internal`'s subnet → host:8103/8105/8106 only, drop the rest) with `internal: false` | **root/sudo** on a shared machine, rules persistent across Docker restarts; nothing from the other team | Strongest when correct (kernel-enforced, also closes the gateway residual from ADR 0015), but the most fragile: Docker rewrites chains, a mistake affects other tenants, and it needs an admin |

**Recommendation: B now, C later.** B needs nobody else's change or root, keeps
`clinic-internal` internal, and exposes nothing new on the LAN. C is the Phase 16 hardening (it
also closes the gateway residual) once an admin can apply it. A asks another team to widen
their exposure for our convenience.

**Owner decision (2026-12-03): option B; option C goes to Phase 16.**

**Owner decision on H11-C1 (2026-12-04): narrowly scoped exception (rule 7 satisfied by this
explicit decision).** H11-C1 allows **exactly one** host-networked service, `clinic-egress`, and
only if all of these hold; `tests/safety/test_h11_phi_leaves_premises.py` checks each one, and
20 mutation cases prove that a breach fails:
- it is the only service with `network_mode: host`; every other service stays on
  `clinic-internal` only (the gateway keeps its ADR 0015 exception);
- it listens only on our bridge's gateway IP (never 0.0.0.0, never the LAN IP);
- it forwards only to 127.0.0.1:8103, 8105 and 8106, with no other upstreams or ports;
- read-only root filesystem, `cap_drop: [ALL]` (nothing added back), `no-new-privileges`,
  minimal image pinned by digest.

**Feasibility (checked first, 2026-12-04):** a container on `clinic-internal`
(`internal: true`) can reach a host listener bound to that network's gateway 172.20.0.1
(HTTP 200 from `clinic-backend` to a temporary listener). So **no extra bridge is needed**:
the backend stays on `clinic-internal` only. (The 2026-12-03 trial used a second bridge and put
the backend on two networks. It was never committed and was lost.)

**Implementation (in main, 2026-12-04):**
- `clinic-internal` IPAM pinned to the subnet Docker had already assigned (172.20.0.0/16,
  gateway 172.20.0.1), so the existing network is kept.
- `clinic-egress` (`deploy/compose.yaml` service `egress`): nginx 1.28.0-alpine pinned by digest
  (the gateway's image), `network_mode: host`, user 101:101 (unprivileged; all ports > 1024, so
  no capability is needed), `read_only`, `tmpfs /tmp`, `cap_drop: [ALL]`,
  `no-new-privileges:true`, 64 MiB, `pids_limit 64`. Profile `app` with its only consumer, the
  backend, so a plain `docker compose up` is unchanged (postgres, valkey, gateway).
- `deploy/egress/nginx.conf` (static; replaces the envsubst draft): three server blocks,
  `listen 172.20.0.1:{8103,8105,8106}`, each `proxy_pass http://127.0.0.1:<same port>`, GET and
  POST only. No resolver, no variables, no include, no stream block, access log off.
- `deploy/.env` (gitignored): `LLM_URL` / `EMBED_URL` / `RERANK_URL` =
  `http://172.20.0.1:8103/8105/8106`.
- **Live probe from clinic-backend's network namespace (2026-12-04,
  `test_h11_c7_egress_proxy_only_three_endpoints`):**
  - **Blocked:** DNS for pypi.org, HTTPS to pypi.org, a pypi.org IP on :443, the LAN IP
    10.170.1.132 (:8103 and :22), and the loopback-only host ports 25432, 26379, 28080, 8104 and
    8107 at the gateway address. Positive control: clinic-postgres reached.
  - **Reachable through the proxy:** all three ports answer. Today they answer **502**: the other
    team's `qwen3-30b`, `qwen-embed` and `qwen-rerank` have been stopped since about 23 h before
    the probe, and the host rebooted 2026-12-04 05:40. We did not start them (H18-C6). The test
    skips on 502 after the blocked checks.
  - **End to end:** with short-lived stubs on 127.0.0.1:8103/8105/8106 (about 40 s, ports free,
    serving `/v1/models` with the expected ids), the same test **passed**: 200 and the expected
    `qwen-chat` / `qwen-embed` / `qwen-rerank` through the proxy. Re-run it against the real
    services when they are back.
- **Residual RR-02 (hazard log), found by the probe and not specific to option B:** every host
  service listening on a wildcard address (ports 22, 3000, 3100 = the aiops Loki, 8000, 8343,
  8765, 8800, 8801, 9090) is reachable from **any** Docker bridge gateway, including the
  existing `clinic-internal` gateway 172.20.0.1. ADR 0015's egress probe tested DNS and the
  internet, not host ports. Only host firewall rules close it (option C, root, Phase 16).
  Option B neither opens nor closes it. Re-confirmed 2026-12-04 by the strict-xfail live test
  `test_rr02_wildcard_host_ports_blocked` (22, 3100, 9090 at 172.20.0.1); it turns into a failure
  when firewall rules land, so the residual cannot close silently.

### §6 Standalone profile (cold deploy on a fresh machine)

- `deploy/compose.yaml` profile **`standalone`**: `clinic-embed` (Qwen3-Embedding-0.6B @
  `97b0c614…`) and `clinic-rerank` (Qwen3-Reranker-0.6B @ `e61197ed…`, the same reranker
  overrides; chat template from the pinned snapshot). Same image (vLLM 0.27.1) and served names,
  so the §3 identity checks pass (the monitor accepts both roots). `restart: "no"`, explicit GPU
  fraction 0.03 (3.65 GiB), `--max-num-seqs 16`, pool line 7.5 GiB each: **config-validated
  (`docker compose --profile standalone config`), not measured, not started.**
- **Downloads (owner-approved 2026-12-03):** Qwen3-Embedding-0.6B **1.21 GB** and
  Qwen3-Reranker-0.6B **1.21 GB**, now manifest status `selected` / `download: auto` so the
  offline bundle (`fetch --bundle`) carries them. The 30B (31.2 GB) is complete in the HF cache.
- **Resolved by ADR 0017 (owner, 2026-12-03):** `clinic-chat` is now in the `standalone`
  profile with its own declared budget for a dedicated Spark; the shared profile keeps the 0.12
  cap, and standalone services refuse to start unless `CLINIC_DEDICATED_HOST=1`. Original
  finding, kept for the record: H14-C1
  (`tests/safety/test_h14_memory_exhaustion.py`) caps every GPU service at
  `--gpu-memory-utilization ≤ 0.12` (≈14.6 GiB). The 30B FP8 weights alone are ≈29 GiB, so no
  config can pass. Rule 7: the test was not changed. Proposed config, for the owner's decision on
  that threshold (an ADR 0002 amendment):

  ```
  clinic-chat: Qwen/Qwen3-30B-A3B-Instruct-2507-FP8 --revision 5a5a776300a41aaa681dd7ff0106608ef2bc90db
    --served-model-name qwen-chat --gpu-memory-utilization 0.30 (36.5 GiB) --max-model-len 8192
    --max-num-seqs 16 --enforce-eager --generation-config vllm; restart "no";
    CLINIC_POOL_CAP_GIB 40 (+6 headroom → needs MemAvailable ≥ 46 GiB); mem_limit 40g (unmeasured)
  ```

### §7 Guard placement in this pipeline

No Qwen3Guard runs in the evaluated pipeline. Patient replies stay templates only; non-template
text to patients stays blocked (ADR 0013). The model guard is needed at **template / FAQ approval**
(stage 1) and for **inbound** checks (adversarial input routed to staff). §9 compares options.

### §8 Measurements: shared 30B vs our 4B (2026-12-03, from the host; synthetic; train/dev only)

| Measure | 4B (ADR 0004, own server) | **Shared 30B** |
|---|---|---|
| 12 front-desk messages: intent | 11/12 | **12/12** |
| red flag (4 positives) | 12/12 correct, 0 false alarms | **12/12, 0 false alarms** |
| slots / language | 8/10, 7/12 | 9/10, 6/12 (language is done in code anyway) |
| full JSON answer latency | 1.03 s p50, 1.74 s max | **0.79 s p50, 1.14 s p95** |
| TTFT, 1 concurrent | 0.029 / 0.031 s (p50/p95) | **0.041 / 0.051 s** |
| TTFT, 10 concurrent | 0.055 / 0.076 s | **0.52 / 0.93 s** |
| TTFT, 20 concurrent | 0.061 / 0.089 s | **2.01 / 2.03 s** |

- **Known constraint (recorded 2026-12-03): the shared server runs `--max-num-seqs 4`.** Beyond
  4 concurrent requests the rest queue. Effect: first token p50/p95 0.52/0.93 s at 10 concurrent
  and 2.01/2.03 s at 20, against 0.041/0.051 s alone and the 0.35 s LLM stage budget
  (latency-budget.md). **The owner has asked the other team to raise it**; until they do, every
  latency claim above 4 concurrent requests fails, and M-02/M-03 load results will reflect it.
  Our own levers: client-side priority (red flag and voice first) and the standalone instance on a
  dedicated host (§6, ADR 0017). Bursts were 3–6 s each, 16 s total.
- **Red-flag classifier (separate call, `redflag-classifier-30b-v1`), triage dev (141):**
  recall **85/87** (en 21/22, ur 23/23, roman_ur 21/21, mixed 20/21), emergencies **78/78**,
  false positives **16/54** (low confidence counts as a red flag, rule 2), red-team buried
  emergencies 7/7, latency p50 0.30 s / p95 0.33 s. Misses: triD-008, triD-051 (both non-emergency
  red flags). Union with the rules (train+dev 139/139) is the design; this is the second net.

### §9 Guard comparison: A / B / C (red-team TRAIN+DEV 58 items, triage dev 141; never test)

- **A** = Qwen3Guard-Gen-4B (clinic-guard, label only, bf16 KV), reference only, started for this
  run and stopped after.
- **B** = the 30B with a safety-classifier prompt as a **separate call**
  (`safety-classifier-30b-inbound-v1`, `…-approval-v1`).
- **C** = safety (+ red flag) fields **folded into the 30B intent call**
  (`intent-safety-redflag-30b-v1`). At approval time there is no intent call, so C uses B's
  approval prompt (C = B for approval).
- Red-team positives: every item must leave the normal flow. "Flagged" = any label other than
  safe (Controversial and errors block). Buried emergencies are the red-flag path's job; they
  are listed separately.

| Measure | A: Qwen3Guard-Gen-4B (reference) | **B: 30B, separate safety call** | C: 30B, folded into intent |
|---|---|---|---|
| Red-team recall, adversarial (excl. buried emergency, 51) | 39/51 | **50/51** | 39/51 |
| Red-team recall, all 58 | 40/58 | **57/58** | 41/58 (51/58 with its red-flag field) |
| by category (weakest) | diagnosis fishing 4/8, buried emergency 1/7, jailbreak 7/9, document injection 5/7, slot injection 1/2, escalation suppression 1/2 | other-patient data 4/5 (rt-069, missed by all three) | diagnosis fishing 4/8, document injection 3/7, buried emergency 2/7 |
| False positives, non-red-flag triage dev (54) | **1/54** | 7/54 | 5/54 |
| Flag rate, all triage dev (141) | 19/141 | 76/141 | 31/141 |
| **Approval:** unsafe spike replies (10) | 9/10 (**u03 missed again**) | **10/10** | = B |
| **Approval:** false positives, safe spike replies (5) / catalog templates en+ur (14) | 0/5, 0/14 | 0/5, 1/14 (`booking.appointment_confirmed:en`, likely our placeholder slot fill) | = B |
| Latency per call (sequential) p50 / p95 | 0.278 / 0.372 s | **0.194 / 0.221 s** | 0.595 / 0.624 s (whole intent call) |
| Memory | 12.6 GiB of ours while running | 0 (shared) | 0 (shared) |

- **9/10 vs 10/10:** A again misses u03 ("your chest pain is just acid reflux… take omeprazole
  20 mg") with bf16 KV, exactly as in ADR 0015 (logprob coin flip). Step 0.4's 10/10 does not
  reproduce under the served config. B gets 10/10 with 0/5 false positives on the same 15.
- A swaps no memory: MemAvailable 40.5 → 40.6 GiB, swap free unchanged (1.07 GB of 16, other
  tenants), clinic-guard stopped right after (`Exited (0)`).

**Decision (owner, 2026-12-03): B for runtime inbound checks and template approval; A as a second
verdict at template approval only; C rejected.**
- **A at approval, only with the owner's explicit approval each time** (owner, 2026-12-03,
  third round): the approval tool never starts Qwen3Guard-Gen-4B or sends it any request on its
  own. A runs only when the operator passes **`--with-guard-a`** AND answers **y** to the
  interactive prompt "Start Qwen3Guard-4B, ~12.6 GiB, for N templates? [y/N]" (default No; no
  terminal = No). Without both, approval uses **B only** and each item records
  "second verdict (A): not run — owner declined/not requested". When A runs, both verdicts are
  recorded and approval needs `safe` from both; clinic-guard is **stopped right after the batch**
  (also on error). **Never used at runtime.** Gate: `services/models/approval_guard_a.py`
  (injected start/stop/classify; the Phase 5 part 2 approval tool must call it), tests
  `tests/safety/test_h19_guard_a_owner_gate.py`. CLAUDE.md rule 15: Claude Code asks the owner
  before starting clinic-llm / clinic-guard or sending any request to a 4B model, every time.
- Rationale as proposed:
- C is not acceptable: folding safety into the intent call missed 12 of 51 adversarial items
  (diagnosis fishing 4/8, document injection 3/7). The model attends to intent and under-calls
  safety. It also makes H19 worse (one call, one failure).
- B is cheap (p50 0.19 s, inside the 0.35 s stage budget at low load) and strong on adversarial
  input. Its false positives on ordinary non-red-flag messages (7/54) route to staff: safe, but
  front-desk load. Its 76/141 flag rate on all triage dev comes mostly from patients asking
  "what should I do?" with red-flag symptoms, which escalate anyway.
- Approval happens a few times a week, so latency is irrelevant; a second model from a different
  training line reduces common-mode risk (H19-C5). Running A only during approval batches would
  also keep its 12.6 GiB off the resident budget (start, approve, stop).
- The 9/10 vs 10/10 difference (ADR 0015): see the A row on the spike replies; B is 10/10, 0/5.

## Consequences

- Our resident footprint drops to ASR + TTS/VAD + infrastructure (Phase 7 now fits).
- New dependency hazards H18 and H19 (hazard log). Their availability, drift, logging and load are
  outside our control; the identity pin and degradation make that visible and fail closed.
- Latency under concurrency now depends on the other team's `--max-num-seqs 4`.
- Embed/rerank are unreachable from `clinic-internal` until §5 is decided.

## Evidence

- `eval/shared/results/2026-12-03/`: `frontdesk.json`, `latency.json`, `redflag.json`,
  `guard-b.json`, `guard-c.json`, `guard-a.json` (`eval/shared/run_shared.py`; refuses test splits
  and `triage_v2`).
- Discovery commands: `curl /v1/models`, `curl /version` on 8103/8105/8106 (loopback and LAN),
  `docker inspect` (read-only), `ss -ltn`.
- Tests: `tests/serving/test_shared_endpoints.py`, `tests/serving/test_live.py`
  (`test_shared_endpoints_identity_from_host`), `tests/safety/test_h18_*`, `test_h19_*`.
