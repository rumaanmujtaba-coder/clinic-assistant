# ADR 0006: Application stack

- **Status:** Accepted (amended 2026-12-01: Valkey replaces Redis. ADR 0010: Valkey 9.0.8
  pulled and pinned by digest; **psycopg 3 replaces asyncpg**, owner-confirmed 2026-12-01)
- **Amended by ADR 0016 (2026-12-03):** model serving: chat, embeddings and reranking come from the shared services on spark-214e; we serve ASR/TTS/VAD only. Own vLLM instances remain for the `standalone` and `standalone-4b` profiles.
- **Amended by ADR 0026 (2026-12-08):** voice: Pipecat is NOT used; the call pipeline is our
  own small asyncio orchestrator (`services/voice/orchestrator.py`) over a WebSocket transport
  (owner-approved 2026-12-08). Reason in ADR 0026 §2.
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

Phase 1 needs a stack for the backend, data stores, web apps and voice pipeline. It must meet
these constraints:

- **linux/aarch64 + CUDA 13** on the shared Spark (ADR 0001)
- **Infrastructure within its 4 GiB line** (ADR 0002)
- **No runtime egress and no hosted AI** (rule 5)
- **Server-side state machines and an append-only audit log** (rules 3, 4)
- A **2-day timeline**, so few moving parts

## Options considered

1. **Backend.** FastAPI (chosen) / Django / a Node backend.
   - Django brings an admin UI we can't use for approvals: they need custom server-side state
     machines.
   - Node splits the language away from the Python ML tooling and the eval harness.
2. **Data.** Postgres + pgvector (chosen) / Postgres + a separate vector DB (Qdrant).
   - A separate vector DB adds a service and memory for a few thousand FAQ passages.
3. **Web.** One React (Vite) app (chosen) / separate patient and staff apps / Next.js.
   - Next.js needs a Node server at runtime.
   - Separate apps double the build and auth work.
4. **Voice.** Pipecat (chosen) / LiveKit Agents / a hand-rolled aiortc pipeline.
   - LiveKit needs its own media server, another service.
   - Hand-rolling means re-implementing VAD and interruption handling.

## Decision

| Layer | Choice | Notes |
|---|---|---|
| Backend | **FastAPI** + Pydantic v2 + SQLAlchemy 2 (async, **psycopg 3**; asyncpg replaced, ADR 0010) + Alembic, Python 3.12 | One `backend` service. The turn engine is shared by chat and voice. Pydantic validates all structured LLM output |
| Database | **Postgres 17 + pgvector** (`pgvector/pgvector:pg17`, present locally) | System of record, FAQ vectors and the **outbox** (durable queue, `FOR UPDATE SKIP LOCKED`). Audit table: the app role has `UPDATE`/`DELETE` revoked, plus a trigger. State transitions go only through `SECURITY DEFINER` functions |
| Cache / ephemeral | **Valkey** (`valkey/valkey`, linux/arm64, version tag + digest pinned at first pull; the pull needs owner approval) | Drop-in for the Redis protocol. Sessions, locks, takeover pub/sub only. Nothing durable. `maxmemory` set |
| Web | **One React + Vite + TypeScript app** | Route trees: `/patient` (chat, booking, voice) and `/staff/{frontdesk,clinician,admin}`. Roles enforced by the API, not the router. Static build served by nginx. Self-hosted fonts, no CDN, no analytics |
| Voice | **Pipecat** with its self-hosted WebRTC transport (aiortc) | Uses only local processors: Silero VAD and our ASR/TTS service clients. **Hosted-service modules are banned** by an import test. No public STUN; LAN or on-premises TURN only. Runs as its own `voice` service |
| Model serving | vLLM `clinic-vllm:0.27.1` (LLM, guard); a Python image for ASR/TTS/embeddings | Caps and preflight per ADR 0002. `VLLM_USE_DEEP_GEMM=0` |
| Edge | **nginx** | TLS with locally provisioned certificates. Not Caddy, because its automatic ACME is outbound traffic. The only published container |
| Jobs | A worker process on the Postgres outbox | No extra queue library |
| Deployment | **docker compose**, linux/arm64 images pinned by ID or digest | App and model services on an `internal: true` network. Every service has a memory cap; GPU services also have their fraction (ADR 0002). Healthchecks drive the degradation table in the design doc |

## Consequences

- **Postgres driver: psycopg 3** (owner decision, 2026-12-01; ADR 0010 §7). One driver covers
  the async backend, the sync migrations, operator scripts and tests. It is **LGPL-3.0**, used
  unmodified as a separately installed library (recorded in `docs/licences.md`). asyncpg is not
  used.

- One language for the backend, voice, worker and eval harness.
- Durable state lives in Postgres only, so losing Valkey drops live sessions but not queues.
- Pipecat moves quickly. It is pinned in `uv.lock`, and our processors sit behind a thin wrapper.
  If its packaged Silero model is used, it is recorded under Libraries in `docs/licences.md`
  (ADR 0003 §7).
- **Valkey instead of Redis** (owner decision, 2026-12-01). Redis 7.4 is licensed RSALv2/SSPLv1,
  not OSI open source. Valkey is BSD-3 and speaks the same protocol, so client libraries are
  unchanged. The local `redis:7.4-alpine` image is not used.
- Library licences (below) go into the Libraries section of `docs/licences.md` when the
  dependencies are added (Phases 2, 6 and 7).
- Revisit only with a strong stated reason, for example a measured memory problem or an
  aarch64 build failure.

## Evidence

- Images present locally: ADR 0001.
- Licences: FastAPI, Pydantic, SQLAlchemy, Alembic, React and Vite are MIT. Postgres and
  pgvector use the PostgreSQL License. Pipecat and nginx are BSD-2-Clause; aiortc is
  BSD-3-Clause. Valkey is BSD-3-Clause (in `docs/licences.md`); Redis 7.4 is RSALv2/SSPLv1.
