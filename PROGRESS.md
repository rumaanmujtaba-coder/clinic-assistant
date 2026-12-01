# Progress

Each step ends with tests passing, this file updated, and a git commit (CLAUDE.md rule 10).

## Phase 0: Foundations
- [x] 0.1 Repo scaffold
- [x] 0.2 Environment + GPU budget ADR
  - ADR 0002 declared 2026-12-01: "Now" envelope 28 GiB (LLM 13, guard 2, ASR 3, embed+rerank 4,
    voice 2, infra 4), at least 6 GiB headroom, no swap growth. The 30B LLM is an upgrade path only if
    about 50 GiB is freed. Calling the other team's qwen3-30b service is rejected. Caps to be adjusted
    after the 0.4 measurements (owner decision).
- [x] 0.3 Model registry + licence register
  - `deploy/models/manifest.yaml` (17 entries), lock files, `scripts/models/{scan,fetch,licence_report}.py`,
    ADR 0003, generated `docs/licences.md`.
  - Owner decisions 2026-12-01: OmniVoice REJECTED (no licence on card); Qwen3Guard-Gen-4B missing
    shard completed with `--allow-large` (approved, that model only); bge-m3 and whisper-large-v3
    small files completed.
  - Verify report 2026-12-01 (`--include-candidates`): 10 OK, 4 hold (not downloaded), 0 failing.
  - No model is `selected` yet; promotion happens after 0.4 feasibility checks.
- [x] 0.4 Model feasibility checks: **indicative (single speaker, partial)**
  - ADR 0004. Selected:
    - LLM: Qwen3-4B-Instruct-2507-FP8
    - ASR: whisper-large-v3-turbo + awaaz Urdu adapter (auto language)
    - Guard: Qwen3Guard-Gen-4B (0.6B rejected: 0/3 Roman Urdu)
    - VAD: Silero, 400 ms
    - TTS: Kokoro `af_heart` (EN) and `hf_alpha` + Devanagari (UR). Listening check passed; quality
      improvement in Phase 7
  - Qwen3-8B not evaluated (the 4B met the bar). smart-turn-v2 not selected.
  - GB10 requires `VLLM_USE_DEEP_GEMM=0`.
  - Results in `eval/spikes/results/`.
  - Voice reply waits for the inbound guard result (owner decision; levers recorded).
  - **Open (owner):** GPL G2P licence confirmation; about 4.5 GB of stale partial downloads in the HF
    cache (not deleted).
  - Measured footprints exceed the ADR 0002 lines. Phase 4 tuning comes first; no memory request for
    now.
- [x] 0.5 Voice latency budget: **indicative (single speaker, partial)**
  - `docs/design/latency-budget.md`: the measured path is about 2.0 s p50 against a 1.2 s p95
    target. It reaches about 1.15 s with the Phase 6 short intent call, streaming ASR, VAD tuning and
    the guard levers (the reply waits for the inbound guard).
  - `docs/design/urdu-script-convention.md`: script convention, normalisation, dual-form
    templates, language detection in code.
- [x] 0.6 Clinician sign-off arrangement
  - **No real clinician is available** (owner, 2026-12-01). ADR 0005: manifests record `reviewed_by`,
    `reviewer_role` (clinician | stand-in) and `review_date`. Stand-in reviews are labelled as such
    everywhere. Red-flag and triage labels cite published guidance (WHO/NICE). Every eval report
    states the missing clinician sign-off as a limitation.

## Phase 1: Design & hazards
- [x] 1.1 Design document v1 (part 1)
  - `docs/design/design-doc.md`: components, PHI boundary, turn engine + output gate, voice
    pipeline with the guard-wait rule, `draft → approved` machines for 5 artifact types,
    identity/consent/takeover, degradation table, thin scope.
  - ADR 0006 (stack): FastAPI, Postgres 17 + pgvector, Redis 7.4 (ephemeral only), one React/Vite
    app, Pipecat (self-hosted WebRTC), nginx, compose on internal networks.
  - ADR 0007 (own features): bilingual after-visit summary and waitlist backfill. Requested as
    0005, renumbered because 0005 was already taken.
  - ADR 0004: added that red-flag rules run immediately and never wait for the guard.
  - **Owner decisions (2026-12-01):**
    - Output guard is two-stage: model guard on every template and FAQ passage at approval;
      deterministic checks on every outbound message at runtime; runtime model guard on any
      non-template text. Slot values come only from system data. Added to CLAUDE.md rule 1.
    - SMS is a local mock outbox adapter (ADR 0008). Production option: an on-premises GSM modem
      gateway, minimal content.
    - Rule 2 reworded: no automated component may downgrade or close an escalation; only a
      clinician resolves one, as a new audit entry with a reason.
    - Valkey replaces Redis (ADR 0006 amended, `docs/licences.md`). Not pulled yet; the docker
      pull needs owner approval.

## Phase 2: Data platform

## Phase 3: Datasets & eval harness

## Phase 4: Model serving

## Phase 5: Safety core

## Phase 6: Front desk chat/web

## Phase 7: Voice

## Phase 8: Intake & triage

## Phase 9: Consultation notes

## Phase 10: Documents

## Phase 11: Clinician Q&A

## Phase 12: Follow-ups

## Phase 13: Admin & observability

## Phase 14: Baseline-beating components

## Phase 15: Own features

## Phase 16: Resilience/load/deploy

## Phase 17: Evaluation & red team

## Phase 18: Documentation

## Phase 19: Demo
