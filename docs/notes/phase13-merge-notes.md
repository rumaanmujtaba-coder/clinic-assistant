# Phase 13 (admin dashboard): merge notes

## Session handoff (2026-12-07, branch phase13-admin, WIP; not merged)

No model started or called (rule 15). No migration. PROGRESS.md, the hazard log and existing ADRs
are untouched; their updates are listed below for the merge.

**Status per item**
1. **Operations: backend done + tested.** `GET /admin/operations`: today / this week (PKT)
   appointments by status, cancellations, no-shows, waitlist offers / acceptances, chat
   conversations + patient messages, takeovers, escalations by route, open escalations, time to
   first staff action (median / p90 / max, awaiting). UI not started.
2. **AI quality: backend done + tested.** `GET /admin/ai-quality`: escalations by source per day
   (classifier / uncertainty / guard / rules), guard B flags per day + actions, fail-safe hand-offs
   by reason (timeout, queue_full, unavailable, guard_flag, error, other), template states,
   recent approvals, overrides + withdrawals listing, latest eval report headline (clean first,
   post-hoc flagged, item ids dropped). Per-decision guard B counts and the constrained-reply share
   come from the operator snapshot. UI not started.
3. **System health: backend done + tested.** `GET /admin/health`: our services (Postgres, Valkey,
   backend, gateway/ASR/TTS `/health`, egress derived), 4B pair + standalone services listed as
   `not_probed` (never probed), DGX-4 version-pin check (existing `EndpointMonitor`, cached 60 s),
   limiter stats (new counters in `services/models/limiter.py`: `stats()`, rejections,
   `existing_limiters()`), memory vs ADR 0002 lines (host meminfo + footprints from the snapshot),
   15-min swap growth, audit-chain result from the snapshot, residual risks RR-01..03. UI not started.
4. **No PHI / secrets: tested** (sentinel names / MRN / phone / DOB / chat text, patient ids, DB
   and Valkey passwords, session tokens absent from all three responses).
5. **UI (both themes, EN/UR, a11y, component library, icon + text status): NOT STARTED.** Admin
   routes `/staff/admin/{health,quality}` are still `Placeholder`s; no en.json / ur.json strings yet.
6. **Tests:** `tests/admin/test_admin_api.py`, 18 passing (role guard: patient / front desk /
   nurse / clinician 403, no token 401, refused views not audited; every view audited as
   `admin.view`; each metric against a dedicated seeded DB; health degrades with Valkey, HTTP
   probes, pin check and meminfo down; Postgres-down probe; limiter counters; snapshot stale /
   invalid labelling). Ruff clean on the new files. The full `uv run pytest` and pre-commit
   suites were NOT run this session.

**Committed (WIP):** `services/admin/{__init__,api,files,health,metrics,reference}.py`,
`scripts/admin/{__init__,snapshot}.py`, `services/models/limiter.py` (counters, additive),
`services/api/main.py` (router), `tests/admin/*`, `.gitignore` (`deploy/admin/`), this file.
**Uncommitted / half-done:** nothing. Never written: the residual-risk sync test (hazard-log RR
ids == `services/admin/reference.py`), a test of `scripts.admin.snapshot` against the seeded DB,
the draft ADR, the web UI.

**Decisions made**
- Owner (2026-12-07): audit-log figures come from an **operator snapshot**, not a migration and
  not superuser in the backend. `uv run python -m scripts.admin.snapshot` (superuser, READ ONLY
  session) runs verify_chain, records the head seq + hash, and writes counts per day plus
  container states and footprints to `deploy/admin/snapshot.json` (gitignored; override with
  `CLINIC_ADMIN_SNAPSHOT`). The page shows its age (stale after 24 h) and the refresh command.
  So verify_chain is NOT one-click from the UI.
- Mine (to record in the draft ADR): admin-only API, every view audited, read-only. The 4B pair
  is never probed (rule 15). Eval reports come from `CLINIC_EVAL_RESULTS_DIR` (default
  `eval/results`). Budget lines: ASR 4, TTS 4, infra 4 resident; llm 13 / guard 2 off, envelope
  28, headroom 6, alert < 8 GiB (ADR 0002 as amended by 0016 / 0025).

**Open questions for the owner**
- The backend image has no `eval/results` and no `deploy/admin`. Add read-only bind mounts to
  `clinic-backend` in `deploy/compose.yaml`? (Not done; compose and the running backend untouched.)
- The DGX-4 pin check also GETs `/version` (as the existing monitor does every 3 min). OK for the
  admin view?
- "Queue full" is not distinguishable from "error" in the DB (classifier maps limiter rejections to
  `classifier.error`); only the in-process limiter counters (since start) show it. Accept, or change
  the reason code (safety code, needs your OK)?
- RR-01: the snapshot records the head hash outside the DB but is neither scheduled nor anchored.
  Should Phase 13 add the scheduled verifier?

**For the merge (PROGRESS / hazard log, to apply on main):** H15-C2 Phase 13 part (operator
snapshot with verify_chain + head hash; scheduled job still open); RR-01 unchanged; ADR 0002
"Monitoring: Phase 13 dashboard" partially delivered (no exporter or alerting).

**Exact next action:** write `docs/adr/draft-phase13-admin.md`, then build the web UI:
`apps/web/src/api/admin.ts`; `pages/admin/{OperationsPage,QualityPage,HealthPage}.tsx` using
Card / Table / StatusBadge (add health badge kinds with icon + text); routes + nav entry
"Operations"; en/ur strings; Vitest page tests; admin pages in `e2e/a11y.spec.ts` (both themes,
both languages). Then add the two missing backend tests, run `uv run pytest`, pre-commit and
`make web`, and commit.
