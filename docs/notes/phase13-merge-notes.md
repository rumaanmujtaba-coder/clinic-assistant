# Phase 13 (admin dashboard): merge notes

## Session handoff (2026-12-08, branch phase13-admin; ready for the merge session, not merged)

No model started or called (rule 15). No migration. PROGRESS.md, the hazard log, the safety case
and existing ADRs are untouched; their updates are listed under "For the merge" below.

**Owner decisions (2026-12-08), applied on this branch**
- Read-only bind mounts into `clinic-backend` for `eval/results` and `deploy/admin` only
  (`deploy/compose.yaml`; `CLINIC_EVAL_RESULTS_DIR=/data/eval-results`,
  `CLINIC_ADMIN_SNAPSHOT=/data/admin/snapshot.json`). Pinned by
  `tests/admin/test_admin_reference.py::test_backend_mounts_only_eval_results_and_snapshot_read_only`.
  Create `deploy/admin` before `up` (the snapshot command does), or docker creates it as root.
- Model versions in the health view reuse the existing 180 s `EndpointMonitor` results: new
  read-only registry `services.models.shared.existing_monitors()` (additive, weak references);
  `services/admin/health.py::EndpointPins` only reads `status()`; no request to DGX-4 (tested).
  The old 60 s `EndpointPinCache` (own GETs) is gone. Endpoints no monitor watches yet show
  `not_checked`, and do not count as "egress up".

**Owner decisions for the merge session on main (NOT done on this branch)**
- **Separate reason code for queue-full / capacity hand-offs: approved in principle.** It is
  safety-layer code (`services/safety/classifier.py` ~l.305: reason code
  `classifier.{status}`, and a limiter rejection arrives as status `error`; check the intent and
  guard B paths the same way), so change it on `main` with its safety tests: e.g.
  `classifier.queue_full`, still fail-closed (= red flag / staff hand-off, rule 2).
  `services/admin/metrics.py` (~l.214) already counts any code containing `queue_full` as
  `queue_full`; drop the "counted under Error" note
  (`admin.q.queueFullNote`, en/ur) once old rows age out of the 14-day window.
- **Scheduled audit-chain check (RR-01) is Phase 16, not Phase 13.** Hazard log RR-01 "Closed by"
  and safety-case §G6 / residual-risk table: "Phase 13" -> "Phase 16 (scheduled verifier +
  head-hash anchoring); Phase 13 operator snapshot records the head hash". The dashboard's RR-01
  label already says Phase 16 (`services/admin/reference.py`).

**Status per item**
1. Operations: backend + page `/staff/admin/operations` (nav "Operations", first in the admin nav).
2. AI quality: backend + page `/staff/admin/quality`.
3. System health: backend + page `/staff/admin/health` (still the admin home).
4. No PHI / secrets: tested (backend sentinels; the pages only render the counts-only responses).
5. UI: done. Card-style sections, `Table`, `UrgencyBadge`, new `components/HealthBadge.tsx` (icon
   + text, never colour alone, never red-flag styling; shown in the component gallery). Not added
   to `StatusBadge`: `tests/safety/test_h17_alert_missed_in_ui.py` pins exactly 10 StatusBadge
   kinds (rule 7). EN + UR strings (`admin.*`, `health.*`). Owner: please check the Urdu wording.
6. Tests: `tests/admin/` (API 20, snapshot command 3, reference + compose 4),
   `apps/web/tests/admin.test.tsx` (8), `e2e/a11y.spec.ts` + 3 admin pages × 2 themes × 2 languages.
   Results of the full runs are in the commit message of this session.

**Draft ADR:** `docs/adr/draft-phase13-admin.md` (number assigned at merge).

**For the merge (PROGRESS / hazard log / safety case, to apply on main):**
- PROGRESS: Phase 13 admin dashboard delivered (three pages, operator snapshot, read-only mounts).
- Hazard log H15-C2: Phase 13 part = operator snapshot with verify_chain + head hash; scheduled
  job -> Phase 16. RR-01 "Closed by" -> Phase 16 (see above).
- ADR 0002 "Monitoring: Phase 13 dashboard": partially delivered (on-page alerts; no exporter or
  alert delivery).
- Rename the draft ADR to the next free number and set Status: Accepted.

---

## Earlier handoff (2026-12-07)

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
