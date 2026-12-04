# ADR 0020: Shared model services moved to DGX-4; the evaluated pipeline spans two Sparks

- **Status:** Accepted (owner decision, 2026-12-04). **Amends ADR 0016** §1 (what runs where),
  §2 (discovered endpoints), §3 (version pinning), §5 (egress upstreams, H11-C1 exception) and
  §8 (latency). **Open deviation** from the brief's "One DGX Spark. Shared." (§7): the owner is
  negotiating it with the evaluator.
- **Date:** 2026-12-04
- **Deciders:** Rumaan Mujtaba

## Context

The other team moved the three services we share (ADR 0016) — Qwen3-30B-A3B-Instruct-2507-FP8,
Qwen3-Embedding-0.6B and Qwen3-Reranker-0.6B — from this machine (DGX-3, spark-214e) to **DGX-4
(spark-b969)**. Our application stays on DGX-3. The ADR 0016 pins (vLLM 0.27.1, `/models/…`
roots) and the egress proxy upstreams (127.0.0.1:8103/8105/8106) no longer describe anything
that exists.

Applicable rules: 1 (fail closed, front desk always reachable), 4 (endpoint identity on every
call), 5 (no PHI off the premises, licensed open-weight models only), 6 (synthetic data only),
7 (safety tests changed only on the owner's explicit decision, recorded here), 11 (GPU budget),
13, 15 (no 4B model involved in this change).

## Options considered

1. **Use DGX-4's endpoints through clinic-egress** (chosen, owner). No GPU cost on DGX-3; the
   same models and served names; the egress exception keeps exactly one narrow path out.
   Cons: the pipeline now spans two machines (§7) and a LAN hop (H18-C7).
2. **Run our standalone profile on DGX-3** (ADR 0017). The 30B needs ≈36.5 GiB at util 0.30;
   ADR 0017 refuses standalone services on a shared host, and the shared budget (0.12 per
   service, H14-C1) is not loosened. Not possible without a new owner decision.
3. **Stop the AI features until a single-Spark setup exists.** Safe (the front desk works without
   models) but blocks Phase 5.3's measurements indefinitely.

## Decision

### §1 What runs where (replaces ADR 0016 §1 "Owner" column for the shared rows)

| Function | Service | Host |
|---|---|---|
| Chat LLM (intent, red-flag classifier, guard B, staff features) | `qwen-chat` | **DGX-4** (other team) |
| Embeddings / reranking | `qwen-embed`, `qwen-rerank` | **DGX-4** (other team) |
| ASR, TTS, VAD, Postgres, Valkey, backend, gateway, clinic-egress | ours | DGX-3 |
| clinic-llm / clinic-guard (4B), standalone chat/embed/rerank | ours, off | DGX-3 (4B) / dedicated host (standalone) |

DGX-3's GPU budget (ADR 0002/0017) is unchanged; nothing of ours moved. Shared endpoints remain
acceptable **only because all data is synthetic** (rule 6); production still requires
clinic-controlled instances (H18-C4).

### §2 Discovered endpoints (2026-12-04, read-only GETs from DGX-3; nothing on DGX-4 changed)

Addresses: `DGX4_HOST`, `DGX4_CHAT_PORT`, `DGX4_EMBED_PORT`, `DGX4_RERANK_PORT` in the gitignored
`deploy/.env`. The LAN address is also written in `deploy/egress/nginx.conf` and the H11-C1 test
(it is an address, not a credential); a test checks the two agree.

| Port | `/v1/models` id | root | `max_model_len` | `/version` |
|---|---|---|---|---|
| 8103 | `qwen-chat` | `Qwen/Qwen3-30B-A3B-Instruct-2507-FP8` | 16384 | `0.23.1rc1.dev1067+g487dfb341` |
| 8105 | `qwen-embed` | `/home/tmc/Desktop/models/Qwen3-Embedding-0.6B` | 8192 | `0.23.1rc1.dev1067+g487dfb341` |
| 8106 | `qwen-rerank` | `/home/tmc/Desktop/models/Qwen3-Reranker-0.6B` | 8192 | `0.23.1rc1.dev1067+g487dfb341` |

- **vLLM is a different build from DGX-3's 0.27.1**: a 0.23.1 release-candidate dev build
  (`g487dfb341`). Our own image (clinic-vllm:0.27.1) is unchanged.
- **Chat `max-num-seqs`: not exposed** (no `/server_info`; `/metrics` has no scheduler config).
  `vllm:cache_config_info` shows `gpu_memory_utilization 0.3`, prefix caching on, 47 632 KV
  tokens (`kv_cache_max_concurrency` 2.9 at the full 16 384 length). **Observed:**
  `vllm:num_requests_running` never exceeded **4** while up to 16 waited during our bursts (§6),
  so it behaves as `--max-num-seqs 4`, as on DGX-3.
- **Known limitation — weight revisions cannot be verified remotely.** Embed and rerank serve
  from local folders, so no Hub revision is visible; the chat root is a Hub repo id but its
  snapshot revision is not reported either. On DGX-3 we could hash the files against our lock
  (ADR 0016 §2); on DGX-4 we can only pin what the server reports (served id, root, vLLM
  version). A silent weight swap behind an unchanged root and version would not be detected.
  `ModelCallRecord.model_id` still carries our manifest revision: it states what we **expect**,
  not what was verified. Closes only with clinic-controlled instances (H18-C4) or the other team
  sharing file hashes.
- Licences unchanged: all three are Apache-2.0 and in `docs/licences.md` (rule 5).

### §3 Version pinning (`services/models/shared.py`, amends ADR 0016 §3)

- Expected identity for the **shared** profile = the table above, exactly: served id, the single
  DGX-4 root, and vLLM `0.23.1rc1.dev1067+g487dfb341`. The old DGX-3 roots (`/models/…`) were
  removed.
- `CLINIC_MODEL_PROFILE` (`deploy/.env`, default `shared`) selects the accepted identity:
  `shared` accepts only DGX-4's; `standalone` accepts only our own instances (Hub repo root,
  vLLM 0.27.1, ADR 0016 §6 / 0017); anything else accepts nothing. Before this, the embed/rerank
  roots of both deployments were accepted together; now DGX-4 drifting to *our* standalone
  identity is also caught.
- Default URLs are the clinic-egress listeners `http://172.20.0.1:8103/8105/8106`.
- Same monitor behaviour: startup + every 180 s, any mismatch or fetch failure → UNAVAILABLE.

### §4 Egress proxy (owner-approved update to the H11-C1 exception)

Unchanged: **exactly one** host-networked service (`clinic-egress`), listening **only** on the
clinic-internal gateway 172.20.0.1, read-only, `cap_drop: [ALL]`, `no-new-privileges`, uid 101,
nginx pinned by digest, GET/POST only, no resolver / variables / include / stream.
**Changed:** its upstreams are now **exactly** `DGX4_HOST:8103`, `:8105`, `:8106` (same port as
each listener) **and nothing else**; 127.0.0.1 upstreams are gone.

`tests/safety/test_h11_phi_leaves_premises.py` (changed on this owner decision, rule 7):
- C1 requires each `proxy_pass` to be `http://<DGX-4>:<same port>`; new mutation cases fail on
  another LAN host, the old loopback upstream, another DGX-4 port (22), a port swap, a hostname
  instead of the address; the previous cases (0.0.0.0, LAN listen, extra listen, variable,
  resolver, include, stream, fourth server, compose mutations) are kept.
- New `test_h11_c1_egress_upstreams_match_env`: the committed upstreams equal `DGX4_HOST` and
  `DGX4_*_PORT` from `deploy/.env` (skips where no `.env` exists).
- C7 live probe (from clinic-backend's namespace) now also requires DGX-4 **direct** (8103/8105/
  8106) and DGX-4's other ports (22 and 443, both open on the LAN; 8104 and 8107) to be
  blocked.

The stale `CLINIC_SHARED_*_UPSTREAM` lines in `deploy/.env` (old DGX-3 addresses; read by no
code since the envsubst draft was removed) now name the DGX-4 upstreams. `.env.example`
documents the DGX4_* variables with a placeholder address.

### §5 Restart policies

After two reboots today: every service in the default and `app` profiles (postgres, valkey,
backend, egress, gateway) is `restart: unless-stopped` (checked in compose and on the running
containers). **Kept at `"no"` on purpose:** clinic-llm and clinic-guard (rule 15 and ADR 0016 §9:
a 4B model starts only with the owner's go-ahead and Guard A is stopped right after each batch —
auto-restart would break both) and the standalone services (ADR 0017: dedicated host only).

### §6 Measurements (2026-12-04, synthetic, through clinic-egress from DGX-3)

Time to first token, 16-token streamed answer (`eval/shared/run_shared.py latency`, the ADR 0016
§8 method), p50 / p95:

| Concurrent | Requests | Burst | **DGX-4 via egress** | DGX-3 shared (ADR 0016 §8) | Stage budget |
|---|---|---|---|---|---|
| 1 | 20 | 7.1 s | **0.077 / 0.160 s** (max 0.332) | 0.041 / 0.051 s | 0.35 s |
| 10 | 30 | 2.8 s | **0.453 / 0.924 s** | 0.52 / 0.93 s | 0.35 s |
| 20 | 40 | 4.3 s | **1.66 / 1.94 s** | 2.01 / 2.03 s | 0.35 s |

- Total 20.3 s wall, every burst well under the 2-minute limit (shared service).
- At 1 concurrent the LAN hop + proxy add ≈ 36 ms p50 and ≈ 110 ms p95 (still inside 0.35 s).
  At 10 and 20 the `max-num-seqs 4` queue dominates, as before; the 1.2 s voice p95 target
  cannot be met above 4 concurrent turns until the other team raises the limit (H18-C5).
- One request each from inside clinic-backend through the proxy: chat `"ok"` 0.14 s, embed
  1024-dim 0.15 s, rerank ordered correctly (0.152 vs 0.0) 0.08 s.
- **Not re-measured on DGX-4:** the ADR 0016 §8/§9 quality numbers (front-desk intent, red-flag
  classifier, guard A/B/C) were taken on DGX-3's vLLM 0.27.1. Same model id, different server
  build and unverifiable revision (§2): they are re-run as part of Phase 5.3's pending runs, not
  assumed to carry over.

### §7 Open deviation: two Sparks

The brief says "One DGX Spark. Shared." The evaluated pipeline now uses DGX-3 (our services) and
DGX-4 (models). **This is an open deviation**, being negotiated with the evaluator by the owner.
Until resolved, every report states it. ADR 0016 option 3 ("models on other Sparks", rejected
for breaking the one-Spark constraint) is now what happens, by necessity rather than choice; the
single-Spark answer remains the standalone profile on a dedicated machine (ADR 0017).

## Consequences

- The AI layer is unblocked: the 30B answers again (Phase 5.3 can resume, in the order in
  PROGRESS.md).
- New failure mode: the LAN path between the Sparks (H18-C7). It fails closed like an outage.
- Prompts (synthetic) now cross the LAN in plain HTTP to another machine whose logging we do not
  control (H18). Acceptable only for synthetic data; a production deployment would need
  clinic-controlled instances on the clinic's own host (H18-C4).
- RR-02 (wildcard host ports on DGX-3 reachable from bridge gateways) is unchanged.
- Revisit when: the evaluator rules on §7, the other team changes the build, port, root or
  `max-num-seqs`, or a dedicated Spark becomes available.

## Evidence

- Discovery: `curl /version`, `/v1/models`, `/metrics`, `/load` on DGX4_HOST:8103/8105/8106
  (2026-12-04, read-only).
- `eval/shared/results/2026-12-04/latency.json` (records endpoint, served id, root, vLLM version)
  and `dgx4-queue-sample.txt` (running/waiting counts sampled during the bursts).
- `uv run pytest -m live` 2026-12-04: 8 passed, 4 skipped (4B containers off), 1 xfailed (RR-02):
  `test_h11_c7_egress_proxy_only_three_endpoints` passed (all three 200 with the expected ids;
  pypi DNS/HTTPS/IP, this host's LAN IP :8103/:22, DGX-4 direct and its other ports, loopback-only
  host ports blocked); `test_shared_endpoints_identity_from_host` passed against DGX-4.
- Tests: `tests/serving/test_shared_endpoints.py`, `tests/safety/test_h11_phi_leaves_premises.py`,
  `tests/safety/test_h18_shared_service_dependency.py` (H18-C2 pin literal updated; new H18-C7).
