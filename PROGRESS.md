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
- [ ] 0.4 Model feasibility checks
- [ ] 0.5 Voice latency budget
- [x] 0.6 Clinician sign-off arrangement
  - **No real clinician is available** (owner, 2026-12-01). ADR 0005: manifests record `reviewed_by`,
    `reviewer_role` (clinician | stand-in) and `review_date`. Stand-in reviews are labelled as such
    everywhere. Red-flag and triage labels cite published guidance (WHO/NICE). Every eval report
    states the missing clinician sign-off as a limitation.

## Phase 1: Design & hazards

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
