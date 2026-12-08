# ADR 0028: Admin dashboard: operations, AI quality, system health

- **Status:** Accepted (written on branch `phase13-admin` as draft-phase13-admin; merged to `main`
  and numbered 2026-12-08)
- **Date:** 2026-12-08
- **Deciders:** Rumaan Mujtaba (project owner); Claude Code (implementation)
- **Relates to:** ADR 0002 "Monitoring" (partly delivered here), ADR 0010 (audit log, H15-C1/C2),
  ADR 0016 / 0020 (shared models on DGX-4, version pins, limiter), ADR 0019 (web shell)

## Context

Phase 13 gives the owner/admin one place to see how the clinic and the AI layer are doing, and
whether the machine is within its budget. Constraints:

- Rule 4 / H15-C1: the backend's database role may only INSERT into `audit_log`. Figures that
  live only in the audit log (guard B decisions per label, escalations raised by source,
  constrained replies) cannot be read by the backend.
- Rule 15: the 4B pair (`clinic-llm`, `clinic-guard`) must never be started, probed or called
  without the owner's go-ahead.
- Rule 5 / H11: no PHI leaves the premises; the dashboard must not become a new PHI surface.
- Rule 11 / ADR 0002: the machine is shared; the dashboard must not add load to DGX-4.
- No migration on this branch (coordination rule for parallel phases).

## Options considered

1. **Audit figures: superuser connection in the backend.** Simple; breaks H15-C1's separation
   (a backend compromise could then rewrite the chain). Rejected.
2. **Audit figures: a migration adding a SECURITY DEFINER read function.** Clean; needs a
   migration (not allowed on this branch) and widens the backend's reach into `audit_log`.
   Deferred.
3. **Audit figures: an operator snapshot.** An operator runs a read-only command that verifies the
   chain and writes counts to a gitignored JSON file the backend reads. No new privilege for the
   backend; figures carry their age. **Chosen (owner, 2026-12-07).**
4. **DGX-4 versions: own probe from the health view (cached 60 s)** vs **reuse the backend's
   existing 180 s `EndpointMonitor` results.** The second adds no request to DGX-4. **Chosen
   (owner, 2026-12-08).**

## Decision

1. **Three admin-only, read-only views.** `GET /admin/operations`, `/admin/ai-quality`,
   `/admin/health`, role `admin` only (patient / front desk / nurse / clinician 403, no token 401).
   Every view writes one audit entry `admin.view` (view name, role; no parameters). Refused
   requests are not audited. Pages: `/staff/admin/operations`, `/quality`, `/health`.
2. **Counts, ids, labels and timestamps only.** No message text, patient name / MRN / phone / DOB,
   patient ids, passwords or tokens in any response (tested with sentinels). The eval headline
   drops item ids and free-text fields; clean results are listed before post-hoc ones, which are
   labelled.
3. **Operator snapshot** (`uv run python -m scripts.admin.snapshot`): superuser, `READ ONLY`
   session; runs `verify_chain`, records rows, head seq and head hash, breaks (seq + kind),
   counts per clinic day, and (unless `--no-host`) container states and memory footprints. Written
   atomically to `deploy/admin/snapshot.json` (gitignored; `CLINIC_ADMIN_SNAPSHOT` overrides).
   Exit 1 if the chain is broken, 2 if the database cannot be read. The UI shows the snapshot's
   age (stale after 24 h, or missing / invalid) and the refresh command; it never fabricates a
   figure. verify_chain is therefore **not** one-click from the UI.
4. **Read-only mounts (owner, 2026-12-08).** `clinic-backend` gets exactly two bind mounts, both
   `:ro`: `eval/results` → `/data/eval-results` and `deploy/admin` → `/data/admin`
   (`CLINIC_EVAL_RESULTS_DIR`, `CLINIC_ADMIN_SNAPSHOT`). Neither holds secrets or PHI. A test
   pins the list so nothing else (e.g. `deploy/.env`, the repo, a docker socket) is mounted.
5. **Health probes.** Postgres `SELECT 1`, Valkey `PING`, HTTP `/health` of the gateway, ASR and
   TTS (0.5 s timeout); a failed probe is a status, never an error, and the page still renders.
   `clinic-llm`, `clinic-guard` and the standalone services are listed as `not_probed` (rule 15).
   `clinic-egress` is derived from the DGX-4 results.
6. **DGX-4 model versions (owner, 2026-12-08).** The view reads the last result of the backend's
   existing `EndpointMonitor`s (startup, then every 180 s) through a read-only registry
   (`services.models.shared.existing_monitors()`); it makes **no** request to DGX-4. An endpoint no
   monitor watches yet (built lazily) shows `not_checked`.
7. **Limiter counters** (`services/models/limiter.py`, additive): queue depth, in flight, peak,
   rejections since start, per shared endpoint.
8. **Memory against ADR 0002** (as amended by 0016 / 0025): envelope 28 GiB, headroom 6 GiB,
   resident lines ASR 4 / TTS 4 / infra 4, llm 13 and guard 2 off by default; alert when
   MemAvailable < 8 GiB, swap grows over 15 minutes, or a line exceeds 95 % of its cap.
   Per-container footprints come from the snapshot (the backend cannot see other containers).
9. **Residual risks** RR-01..03 are shown as fixed reference data; a test keeps the ids and their
   hazards in step with `docs/safety/hazard-log.md`.
10. **UI.** Card / Table / StatusBadge from the component library; every status is icon + text,
    never colour alone; both themes; English and Urdu strings; axe checks in both themes and both
    languages.

### Merge session (2026-12-08)

- **Capacity reason code (owner-approved).** A client-queue rejection (`QueueFull`, including
  eviction by a safety call) is recorded as `classifier.queue_full` (new `ClassifierStatus`),
  `intent.queue_full` and guard B reason `queue_full` (inbound and outbound; label still `error`).
  Was `classifier.error`, `intent.unavailable`, `call_failed`. Behaviour is unchanged: every
  non-OK classifier status still escalates (rule 2), intent still hands off, guard B still fails
  closed. Queue TIMEOUT keeps its timeout code. Tests: `tests/safety/test_queue_full_reason_code.py`.
  The dashboard note "counted under Error" (`admin.q.queueFullNote`) can go once rows older
  than this change leave the 14-day window (after 2026-12-22).
- **RR-01 → Phase 16** (scheduled verifier + head-hash anchoring); the operator snapshot records
  the head hash.

## Consequences

- No new database privilege and no migration. Audit-derived figures are only as fresh as the
  last snapshot; the page says so.
- RR-01 stays open: the snapshot records the head hash outside the database but is neither
  scheduled nor anchored. **The scheduled audit-chain verifier is Phase 16 (owner, 2026-12-08).**
- "Queue full" hand-offs are recorded as `classifier.error` in the database (the classifier maps
  limiter rejections to that code). Only the in-process limiter counters show them. A separate
  reason code is approved in principle (owner, 2026-12-08) but is safety-layer code: it is left
  for the merge session on `main` (see merge notes).
- ADR 0002 "Monitoring": dashboard delivered; no exporter, no alert delivery (shown on page only).
- Revisit if a migration window opens (option 2) or if the snapshot needs scheduling (Phase 16).

## Evidence

- `tests/admin/test_admin_api.py`: role guard, audit of every view, each metric against a
  dedicated seeded database, PHI/secret sentinels, graceful degradation, monitor reuse with no
  fetch.
- `tests/admin/test_admin_snapshot.py`: the snapshot command against the seeded database (counts
  only, no write, read-only session, exit codes).
- `tests/admin/test_admin_reference.py`: residual-risk ids vs the hazard log, budget lines,
  backend mounts.
- Web: Vitest page tests and `e2e/a11y.spec.ts` (admin pages, both themes, EN/UR).
- No model was started or called (rule 15). Synthetic data only.
