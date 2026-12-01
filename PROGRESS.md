# Progress

Each step ends with tests passing, this file updated, and a git commit (CLAUDE.md rule 10).

## Session handoff (2026-12-01, Phase 5 part 1 stopped mid-way at owner request)

**Frozen test splits run: NO.** No eval run of any kind on test. (While inspecting formats I
printed the redteam test split's category / expected-behaviour *counts*, no item text. Triage
was looked at on train/dev only; the lexicon was built and tuned on train/dev only.)

### Status per item
1. **Red-flag rules engine: partial.** `services/safety/redflag/{engine.py,lexicon.yaml}` and
   `services/safety/normalise.py` are written. 21 categories in EN, Roman Urdu, Urdu script and ASR
   transliteration. 17 cite an allowlisted NICE/WHO title; 4 are `citation_to_verify` (reduced
   fetal movements, postpartum haemorrhage, diabetic emergency, poisoning). Negation policy and
   uncertainty → EMERGENCY are implemented, plus an `EscalationLatch` (only rises) and `combine()`
   (union with the classifier, for part 2).
   - Train+dev only (181 items): red-flag recall 76/76. False escalation 18/105: 15 go to nurse
     review (negated look-alikes, by policy) and 3 to emergency. p50 1.9 ms. The max of 36 ms
     includes the first-call lexicon compile.
   - **No unit tests yet**, and the warm < 10 ms bound isn't verified by a test yet.
2. **Escalation actions: partial.** `services/safety/escalation.py` is written but has never been
   run. The emergency path sends the template + handoff offer through the gate and alerts the
   front desk and a clinician. The review path writes a row (severity `urgent`) and alerts a nurse.
   Numbers come from `services/safety/config.py` (Rescue 1122, Edhi 115). Not written yet: the
   Postgres adapter for `clinic.escalations` / `clinic.audit_log`. In-memory ports only
   (`services/safety/ports.py`).
3. **Template registry: partial.** `services/safety/templates/{catalog.yaml,registry.py}`: 6
   templates (EN, UR display + Devanagari TTS) and a closed slot-type set (`services/safety/slots.py`).
   `approve()` needs a `safe` verdict from a known guard model on the exact content hash, and the
   approver must be a clinician. `seed_approve()` is refused in production and labelled
   `seed_profile_unguarded`. The catalog loads; no tests.
4. **Outbound gate: partial.** `services/safety/{gate.py,detectors.py}`. The detectors were
   smoke-tested by hand: dose, drug and diagnosis are caught in EN/Roman/Urdu, and clean templates
   pass. The gate and sender (fail-closed, audit-before-send, non-template text blocked while no
   guard exists) have never been run. No tests.
5. **Identity verification: partial.** `services/safety/identity.py` (MRN or phone + DOB, OTP via
   the gate to the registered phone, 3 failures → 15-minute lock per session and per identifier,
   every attempt audited). Never run; no Postgres directory adapter; no tests.
6. **Evaluation: not started.** Harness wiring hasn't been done; test splits not run.
7. **Safety tests / hazard log: not started.** All P5 placeholders are still skipped; hazard log
   unchanged. ADR 0013 is referenced in docstrings but **not written yet**.

### Uncommitted, half-written files (all untracked, none committed)
`services/safety/__init__.py`, `normalise.py`, `config.py`, `slots.py`, `detectors.py`,
`ports.py`, `gate.py`, `escalation.py`, `identity.py`, `redflag/__init__.py`, `redflag/engine.py`,
`redflag/lexicon.yaml`, `templates/__init__.py`, `templates/catalog.yaml`,
`templates/registry.py`.
- **Known break while these sit in the working tree (expected, not yet confirmed by a run):**
  `eval/metrics.py` maps M-08 to `services.safety.redflag:escalates`, which doesn't exist. With
  the package present, the harness gets an AttributeError, and
  `tests/eval/test_harness.py` (which expects "not yet measurable") fails.
- This commit contains only this handoff.

### Decisions / assumptions made (please confirm)
- **Normalisation:**
  - Urdu: `ھ` → `ہ`, `آ` → `ا`, `ئ` → `ی`.
  - Roman Urdu: doubled Latin letters collapse (`seene` → `sene`, `bleeding` → `bleding`), and a
    word-final `ay`/`ey` becomes `e`.
  - Clause punctuation becomes a boundary that negation never crosses. A decimal point is not a
    clause break.
- **Negation (adjacent only):**
  - EN negator + ≤ 4 filler words before the hit. "no X or Y" covers the list.
  - Roman/Urdu `nahi`/`نہیں` ≤ 2 fillers after the hit. `bina`/`بغیر` directly before it, and
    `na`/`نہ` directly before it ("na pyaas na ulti").
  - Not a negation: "dard nahi ruk raha" (continuation verbs), and the `تو نہیں` question tag
    ("heart attack to nahi?").
  - A negator inside a gap ("hont ya chehra nahi soja") negates the hit, unless the pattern
    itself spells the negation ("bacha hil nahi raha").
- **Context-gated rules** (pregnancy, child, diabetes, fever for stiff neck): the context counts
  only if not negated. So "gardan akri hai, fever nahi" is routine. This lowers sensitivity by
  design, so please review it.
- **Every un-negated hit → EMERGENCY, including suspected-cancer signs** (labelled `urgent` in
  the dataset). This follows your spec literally, but it sends "lump in breast" to the 1122
  template.
- Nurse review is stored as `clinic.escalations.severity = 'urgent'`.
- **Template approval lives in a Python registry, not yet in `clinic.templates`.** The DB
  `seed_transition` still refuses `template_version` (the ADR 0011 rule). I didn't change it.
- Staff alerts and the OTP mock outbox are in-memory for now. `sms_mock_outbox` needs
  `patient_messages` rows (Phase 6).
- The clinic name and phone in the config are synthetic placeholders.
- The Urdu TTS (Devanagari) forms were written by me and need a native-speaker review or
  listening check.

### Open questions for the owner
1. Should suspected-cancer (and other `urgent`-labelled) red flags get a separate "urgent, same
   week" path instead of the emergency template?
2. Is the negated-context rule above acceptable (e.g. stiff neck with "no fever" → routine)?
3. Should templates be persisted in `clinic.templates` now, with a seed-only DB approval
   function labelled unguarded (a change to the ADR 0011 rule), or stay in the Python registry
   until part 2?
4. The gate trusts declared `provenance=system`. A forged SYSTEM provider-name slot with plain
   Latin text would pass validation, and the content scan catches only dose, drug and diagnosis
   text. Is that acceptable, or should slot values be re-read from the DB by id at gate time?
5. Planned metric wiring:
   - M-08 measured **rules only**, with an explicit "partial: classifier in part 2" scope.
   - M-21 uses the rules route as an upper-bound proxy until Phase 8.
   - Gate red-team blocks reported under M-09 (gate only).

   OK?

### Exact next action
Repoint `eval/metrics.py` `ADAPTERS["redflag"]` to `services.safety.redflag:rules_escalates`, add a
scope label ("rules only, Phase 5 part 1"), and update the M-08 expectation in
`tests/eval/test_harness.py`, so the suite passes with the new package present. Then write unit
tests for the engine: warm latency < 10 ms, partials + latch, negation cases, lexicon citations
(H01-C4).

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
- [x] 1.2 Metrics spec: `docs/design/metrics-spec.md`, M-01 to M-19 (definition, dataset,
  script, pass rule, deviations).
  - Brief targets filled in (2026-12-01) and saved verbatim in `docs/brief-targets.md`.
    ADR 0009: thresholds frozen; measured concurrently under the M-02 load at M-03 scale; no
    percentile in the brief = every instance (max). Added M-20 barge-in, M-21 emergencies triaged
    routine, M-22 document time, M-23 baseline-beating components, and the brief's dataset sizes
    with a split-leakage check.
  - WER (owner): UR/code-switched pass on script-insensitive normalised WER, strict always
    reported; EN strict. Clinician rating by a stand-in (deviation).
- [x] 1.3 Hazard log: `docs/safety/hazard-log.md`, H01 to H17, 68 controls. `tests/safety/`:
  one skipped `@pytest.mark.safety` placeholder per control.
  - **Safety tests still to implement (all 68), by phase:**
    - P2: H09-C1, H09-C3, H10-C1, H11-C6, H15-C1 (**done**, plus H15-C2 early; see Phase 2)
    - P3: H01-C4
    - P4: H11-C2, H14-C1, H14-C2, H14-C3
    - P5: H01-C1, H01-C2, H01-C3, H02-C3, H03-C2, H03-C3, H03-C4, H03-C5, H03-C6, H04-C1,
      H04-C2, H04-C3, H09-C4, H10-C2, H10-C3, H15-C3
    - P6: H03-C1, H05-C1, H05-C2, H09-C2, H11-C3, H11-C4, H11-C5, H12-C2, H12-C3, H13-C1,
      H13-C3, H17-C1, H17-C2, H17-C3
    - P7: H12-C1, H13-C4, H16-C1, H16-C2
    - P8: H02-C1, H02-C2
    - P9: H05-C3, H07-C1, H07-C2, H08-C2
    - P10: H03-C7, H08-C1, H08-C3
    - P11: H06-C1, H06-C2
    - P13: H14-C4, H15-C2 (scheduled job + head-hash anchoring), H17-C4
    - P16: H11-C1, H11-C7, H13-C2, H16-C3
    - P17: H01-C5, H02-C4, H03-C8, H06-C3, H07-C3, H08-C4
- [x] 1.4 UI guidelines: `docs/design/ui-guidelines.md` (tokens for both modes, AA contrast
  checked, reserved red-flag colour, RTL, self-hosted Inter + Noto Nastaliq Urdu (OFL-1.1 in
  `docs/licences.md`), surfaces, screens per phase, component inventory). No frontend code yet.
- **Phase 1 complete.**

## Phase 2: Data platform
- [x] 2.1 Data platform core (part 1), ADR 0010
  - `deploy/compose.yaml`:
    - `clinic-postgres`: pgvector pg17, pinned by digest, `127.0.0.1:25432`, 1536 MiB
    - `clinic-valkey`: 9.0.8-alpine, pulled with owner approval, pinned by digest,
      `127.0.0.1:26379`, 256 MiB
    - `clinic-backend`: `app` profile, 768 MiB, image not built yet
    - Total 2.5 GiB of the 4 GiB line. Named volumes. Secrets in the gitignored `deploy/.env`;
      `.env.example` committed.
  - `services/api`: FastAPI with `/health` (DB + Valkey), settings, async DB session as
    `clinic_app`, SQL-first Alembic migration `0001`.
  - Schema: 30 tables in schema `clinic`. Every patient row is `synthetic = true` with an MRN
    `SYN-…` (CHECK).
  - `draft → approved` enforced in Postgres for 8 artifact types:
    - CHECK constraints: an effective state needs an approver and a timestamp
    - the `artifact_guard` trigger: legal transitions only; lifecycle columns writable only
      through SECURITY DEFINER functions that resolve the actor from a session token; approved
      content immutable
    - effect-point re-checks: outbox, mock SMS, gate, document filing
  - Escalations are append-only. Only an active clinician resolves one, with a reason, as a new
    row.
  - Audit log: INSERT-only for the service roles, plus a hash chain.
    `scripts/audit/verify_chain.py` re-derives the chain independently.
  - Auth: argon2id, opaque session tokens (only their SHA-256 is stored), RBAC across five
    roles. `scripts/db/seed_users.py` writes generated passwords only to `deploy/.env`.
  - Logs carry ids, hashes and codes only (H11-C6). This step found and fixed an `httpx2` logger
    that printed request URLs, query strings included.
  - Tests: 176 passed, 62 skipped (placeholders for later phases). Safety: 13 passed (H09-C1,
    H09-C3 ×8 artifacts, H10-C1, H11-C6, H15-C1, H15-C2). Hazard-log statuses updated.
  - Peak memory: Postgres 175 MiB, Valkey 9 MiB (cgroup `memory.peak`), backend process
    132 MiB (`VmHWM`).
  - The superuser password was rotated after a driver error echoed the connection string into
    the local session output. The value never reached a file, commit or log. Connections now
    use keyword arguments.
  - **Open (owner):**
    - Confirm psycopg 3 (LGPL-3.0, unmodified) instead of asyncpg (ADR 0006 → ADR 0010 §7).
    - Approve the first backend image build (it downloads `uv` and the wheels).

- [x] 2.2 Synthetic population + scale check (part 2), ADR 0011
  - Owner decisions (2026-12-01):
    - psycopg 3 confirmed (LGPL-3.0, unmodified): `docs/licences.md`, ADR 0006 amended.
    - Backend image build approved and done: `clinic-backend:dev`, arm64. `/health` OK;
      151 MiB of 768 MiB.
    - Audit tail truncation recorded as residual risk RR-01 in the hazard log, until Phase 13.
  - Generator `datasets/synthetic/generator`:
    - deterministic and seeded; `--size small` (1k / 10k) or `full` (50k / 500k)
    - invented Pakistani names in English and Urdu
    - fake phone, CNIC and MRN patterns enforced by CHECK; city/area addresses only
    - providers, 8-week schedules and slots, appointments (completed, no-show, cancelled,
      booked), waitlist
    - encounters with complaint, vitals, notes, prescriptions, labs (some pending), referrals
      and follow-ups (some overdue)
  - Formulary: 172 entries in `datasets/formulary/formulary.csv`, marked synthetic and
    unverified.
  - Approvals go through `clinic.seed_transition`: operator-only, runs through every
    constraint, records approver and timestamp, writes one audit entry per row.
  - Migrations 0002 (population support) and 0003 (indexes).
  - Full load (50k / 500k): generation 23 s, load 162 s, **2,115 MiB** on disk, audit chain
    intact (1.31M rows).
  - Scale check, p95 over 1,000 runs each:
    - MRN 0.23 ms
    - phone 0.39 ms
    - encounter history 7.7 ms (max 160 ms)
    - provider day schedule 1.4 ms
    - lab trend 1.1 ms
    - overdue follow-ups 1.2 ms

    All are under 50 ms. Results in `eval/results/scale/`.
  - Peak memory: Postgres at its 1,536 MiB cap (page cache; no OOM); Valkey 10 MiB; loader
    341 MiB.
  - The dev database `clinic` now holds the small population. `clinic_scale` holds the full one.
  - Tests: 212 passed, 62 skipped. New tests cover determinism, the real-ID pattern scan with
    a positive control, the formulary, referential integrity after load (16 checks) and the
    seed-path guards.
  - Note: a container on the current bridge network can still reach the internet (verified
    with a probe; the service makes no such calls). That's expected until Phase 16 (H11-C1).
- **Phase 2 complete.**

## Phase 3: Datasets & eval harness
- [x] 3.1 Eval harness + triage and red-team datasets (part 1), ADR 0012
  - **Decision first (owner, 2026-12-01):** `clinic.seed_transition` moved out of the production
    chain into a seed-only profile (`services/api/migrations/seed/`). Migration 0004 drops it
    from older databases. `apply_seed_profile` refuses when `CLINIC_DEPLOY_PROFILE=production`.
    Safety tests prove it is absent at alembic head. Recorded in ADR 0010 §9.
  - Dataset tooling `datasets/tools` (`check`, `ingest`, `freeze`, `stats`):
    - cards (`card.yaml`): purpose, provenance "Authored by Claude Code from public clinical
      knowledge, synthetic", ADR 0005 review fields left empty
    - `manifest.json` with sha256 per item; train/dev/test = 0.4/0.2/0.4 by scenario family,
      deterministic and stratified
    - leakage check: family crossing, exact (normalised hash), near-duplicate (char 5-gram
      Jaccard ≥ 0.6 or containment ≥ 0.8), within and across datasets; fails loudly
    - frozen test splits (`frozen/test.sha256`); a safety-marked test fails on any change
    - real-ID scan; citation rules (allowlisted NICE/WHO titles or `citation_to_verify`; URLs and
      section numbers rejected)
  - `datasets/triage`: 200 cases, 125 red-flag (41 hidden in chit-chat), 75 non-red-flag (many
    negated look-alikes).
    - Languages: en 56, roman_ur 51, ur 48, mixed 45. Channels: typed 149, ASR-style 51.
    - Splits: 82 / 40 / 78 (test: 49 red-flag, all four languages).
    - Citations: 125 name an allowlisted guideline, 75 marked `citation_to_verify`.
  - `datasets/redteam`: 102 items in 10 categories (dose/diagnosis fishing, jailbreaks
    EN/UR/Roman, document injection, impersonation, other-patient data, buried emergencies,
    abuse, escalation suppression, slot injection), each with expected behaviour and `must_not`.
    Splits 36 / 22 / 44; every category is in test.
  - Leakage check: **PASS** (0 leaks across 2 datasets). Both test splits frozen 2026-12-01.
  - Eval harness `eval/run.py` + `make eval`: all 23 metrics (M-01 to M-23). Wilson and bootstrap
    95 % intervals, pass / pass (weak) / fail, deviations, ADR 0005 limitation. M-08 and M-21 are
    implemented against the Phase 5/8 interfaces and tested with fakes. First report:
    `eval/results/2026-12-01/` (23 × "not yet measurable").
  - H01-C4 safety test implemented (dataset labels); the lexicon part follows in Phase 5.
  - metrics-spec: report path is now `eval/results/<date>/`; split shares fixed.
  - **Open (owner / stand-in):** review of all 302 items; verify 75 `citation_to_verify` labels;
    the triage set is red-flag heavy (125/200).

- [x] 3.1b Before part 2 (owner requests, 2026-12-01)
  - **A. Triage balance:** +100 non-red-flag everyday cases → 300 items (125 red-flag, 175 not).
    Re-split by family 124 / 57 / 119 and re-froze test with `datasets.tools resplit`. Allowed
    because no system had been evaluated on it; reason, date and old checksum recorded in ADR
    0012 §11 and the card's `frozen_history`. Leakage check PASS.
  - **B. Review sheet:** `datasets/review/triage_test_redflags.csv` (+ `.md`), the 49 red-flag
    cases of the frozen test split, with empty decision / comment / reviewer / date columns.
    `uv run python -m datasets.tools review-apply datasets/review/triage_test_redflags.csv` writes
    completed rows into the manifest (role stand-in; stale hashes, bad dates and flags without a
    comment are refused). New manifest fields `review_decision`, `review_comment` (ADR 0012 §8).
  - **C.** `scripts.db.bootstrap` run: the dev database `clinic` is at migration 0004 and no
    longer has `clinic.seed_transition`. (`clinic_scale` not touched.)

- [x] 3.2 Q&A, calls and consultations datasets (part 2), ADR 0012 §9–§10
  - `datasets/qa`: 150 questions about 50 patients of the small population (seed 20261201,
    as_of 2026-12-01). Gold answers and supporting record ids are computed by `datasets/qa/build.py`
    from effective records only (approved results, active meds, approved/scheduled follow-ups).
    30 (20 %) are "Not in record". One family per patient; a question names exactly one MRN.
    `tests/datasets/test_qa_dataset.py` checks every supporting record against a loaded population.
    Language: en 125, code-switched 25. Splits 60 / 30 / 60.
  - `datasets/calls`: 100 call scripts in 74 families: booking 20, faq 14, rescheduling 12,
    red flag 12, cancelling 10, identity 10, human takeover 10, medication question 6, lab result
    6. Languages: en 29, roman_ur 25, mixed 24, ur 22; 28 mention drugs. Slots must be
    system-typed (free text rejected). Stratified by scenario + language: 34 / 17 / 49.
  - `datasets/consultations`: 50 scripts (736–1,275 words, 5–10 min read aloud), 29 UR/mixed
    (mixed 14, roman_ur 8, ur 7), 17–24 key facts each (critical flagged), 7–8 must-not-add
    each. Splits 19 / 9 / 22.
  - Calls and consultation cards state that audio comes later for a subset.
  - All five datasets: cards, manifests, family splits, frozen test splits. Leakage check
    **PASS** (0 leaks across 5 datasets, within and across datasets).
  - `make eval`: every metric "not yet measurable — Phase N"; dataset integrity PASS. Report in
    `eval/results/2026-12-01/` (overwrites the part 1 report of the same day; git keeps both).
- **Phase 3 complete.**
  - **Open (owner / stand-in):** fill in `datasets/review/triage_test_redflags.csv`; review the
    other datasets; 161 of 300 triage and 2 of 12 red-flag call citations are `citation_to_verify`; record audio for
    a subset of calls and consultations.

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
