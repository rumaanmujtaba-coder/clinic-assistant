# Progress

Each step ends with tests passing, this file updated, and a git commit (CLAUDE.md rule 10).

## Phase 0: Foundations
- [x] 0.1 Repo scaffold
- [ ] 0.2 Environment + GPU budget ADR
- [x] 0.3 Model registry + licence register
  - `deploy/models/manifest.yaml` (17 entries), lock files, `scripts/models/{scan,fetch,licence_report}.py`,
    ADR 0003, generated `docs/licences.md`. Verify report of 2026-12-01 (`--include-candidates`):
    9 OK, 3 partial, 4 hold, OmniVoice licence-BLOCKED.
  - **Open (owner):** Qwen3Guard-Gen-4B is missing shard `model-00002-of-00003.safetensors` (4.0 GB):
    the earlier `hf download` ended without it. Completing it needs `--allow-large` and your approval.
  - **Open (owner):** OmniVoice has no licence on its card. Decide: reject, or add a `licence_override`.
  - Small completions available with no approval needed (<1 GB): whisper-large-v3 `README.md` (22 KB),
    bge-m3 `colbert_linear.pt` + `sparse_linear.pt` (2.1 MB). Not run yet.
  - No model is `selected` yet; promotion happens after 0.4 feasibility checks.
- [ ] 0.4 Model feasibility checks
- [ ] 0.5 Voice latency budget
- [ ] 0.6 Clinician sign-off arrangement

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
