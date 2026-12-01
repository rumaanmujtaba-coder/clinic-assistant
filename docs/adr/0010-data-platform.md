# ADR 0010: Data platform core (Postgres schema, DB-enforced approvals, audit chain, auth)

- **Status:** Accepted. psycopg 3 confirmed by the owner (2026-12-01); backend image build
  approved (2026-12-01). Amended 2026-12-01 (Phase 3): §9, the seed-only path is a separate
  profile, never applied in production
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

Phase 2 needs the system of record. CLAUDE.md rules 2, 3 and 4 require enforcement **in the
server and database**, not only in application code:

- An unapproved clinical artifact must never take effect.
- No automated component may downgrade or close an escalation.
- AI outputs must be traceable in an append-only audit log.

Other constraints:

- The machine is shared. Other teams run Postgres and Redis on ports 5432, 6379, 18504/18505,
  55432 and 56379.
- Infrastructure has a 4 GiB memory line (ADR 0002).
- Secrets live only in gitignored files (rule 12).

## Options considered

1. **Enforce `draft → approved` in application code only.** Rejected. A code path that skips
   the check, a worker bug or a direct SQL write would let a draft take effect (hazard H09).
2. **Postgres CHECK constraints only.** Rejected as the only layer. A CHECK can't tell who
   wrote the approver id, so any role with UPDATE could write `approved_by` itself.
3. **Layered database enforcement** (chosen): CHECK constraints, a guard trigger and
   SECURITY DEFINER functions that resolve the actor from a live session.
4. **Audit integrity.** Plain append-only grants (chosen) **plus** a hash chain (chosen) /
   an external ledger. An external ledger is a new service; it's deferred, and the head hash
   gets anchored off-database in Phase 13.

## Decision

### 1. Containers (`deploy/compose.yaml`)

| Item | Postgres | Valkey | Backend (`app` profile) |
|---|---|---|---|
| Image | `pgvector/pgvector:pg17@sha256:cf134a76…` | `valkey/valkey:9.0.8-alpine@sha256:139d21c9…` | `clinic-backend:dev` from local `python:3.12.12-slim-bookworm` |
| Container name | `clinic-postgres` | `clinic-valkey` | `clinic-backend` |
| Host port | `127.0.0.1:25432` | `127.0.0.1:26379` | `127.0.0.1:28080` |
| `mem_limit` (= `memswap_limit`) | 1536 MiB | 256 MiB (`maxmemory` 192 MB, `volatile-lru`) | 768 MiB |
| Volume | `clinic-pgdata` | `clinic-valkey` | (none) |

- **Total: 2.5 GiB** of the 4 GiB infrastructure line. The remaining 1.5 GiB is reserved for the
  worker, nginx and frontends.
- **Ports.** Only loopback addresses, and none of the ports other tenants use.
- **Network.** For now, an ordinary bridge network (`clinic-data`), because published dev ports
  need it. Phase 16 moves to `internal: true` behind nginx (H11-C1).
- **Valkey 9.0.8**, not 9.2.1. 9.2.1 had been out for 5 days at pull time; 9.0.x is the mature
  patch line.
  - The password reaches Valkey only through a tmpfs config file written by a shell builtin, so
    it never appears in a process argv (rule 14).
  - `FLUSHALL`, `FLUSHDB`, `CONFIG` and `DEBUG` are disabled.
- **Postgres logging.** `log_statement=none` and `log_min_error_statement=panic`, so statement
  text (which can carry PHI) is never logged (H11-C6).

### 2. Secrets

- `deploy/.env` is gitignored and mode 0600. `deploy/.env.example` is committed.
  `scripts.db.init_env` generates every secret, and `scripts.db.seed_users` generates the seed
  passwords. Neither prints a value.
- Service-role passwords are sent to Postgres as **SCRAM-SHA-256 verifiers computed
  client-side** (`scripts/db/bootstrap.py`), so the plaintext never reaches the server or its
  logs.
- Every psycopg connection uses keyword arguments and every SQLAlchemy URL is a masked `URL`
  object, so connection errors can't echo a password.
- `bootstrap --rotate-superuser` rotates the superuser password.

### 3. Database roles

| Role | Login | Purpose | Notable grants |
|---|---|---|---|
| superuser (`POSTGRES_SUPERUSER`) | yes | migrations and operator scripts only | everything |
| `clinic_owner` | **no** | owns schema `clinic` and every object; SECURITY DEFINER functions run as it | (owner) |
| `clinic_app` | yes | backend | SELECT/INSERT/UPDATE on operational tables; **INSERT only** on `audit_log`; INSERT only on `escalations` and `consents`; EXECUTE on `clinic_transition`, `resolve_escalation`, `queue_patient_message`, `record_gate_result`, `record_template_guard` |
| `clinic_worker` | yes | worker and AI jobs | drafts, outbox, escalations (INSERT), audit (INSERT). **No EXECUTE on `clinic_transition` or `resolve_escalation`**, no access to `users` or `auth_sessions` |

- No service role has DELETE or TRUNCATE on any table.
- PUBLIC has no EXECUTE on any `clinic` function.

### 4. `draft → approved` in the database (rule 3, H09)

Eight artifact tables follow the state machine: `note_versions`, `extracted_fields`, `results`,
`triage_results`, `follow_ups`, `referrals`, `template_versions` and `patient_messages`. Four
layers enforce it:

1. **CHECK constraints** (they hold even for a superuser with every trigger disabled):
   - Any state other than `draft` or `rejected` requires `approved_by` and `approved_at`.
   - `rejected` requires a rejector, a timestamp and a reason.
   - Effect states carry their timestamp (`filed_at`, `scheduled_at`, `issued_at`, `queued_at`,
     `sent_at`).
   - `sent` requires `gate_result = 'pass'`.
   - Approving a template version requires a stage-1 guard verdict of `safe` (rule 1).
   - `origin = 'ai'` requires `model_id`, `prompt_version` and non-empty `source_links`
     (rule 4).
2. **The `artifact_guard` trigger:**
   - Rows are inserted only as `draft`.
   - Only legal transitions are allowed (the `artifact_transitions` table, which only the owner
     can write).
   - Lifecycle columns (state, approval, rejection, effect, gate and guard fields) can change
     **only when `current_user = clinic_owner`**, which means only inside the SECURITY DEFINER
     functions.
   - Content of a non-draft row is **immutable** (H09-C3).
   - Rows are never deleted.
   - Editing a draft template clears its guard verdict.
3. **SECURITY DEFINER functions** resolve the actor **from the session token inside the
   database** (`actor_from_session`), so a caller can't just claim a clinician's id.
   - `clinic_transition` checks the role allowed for each transition. Clinical extracted fields
     need a clinician; demographic fields also allow the front desk. Each transition writes an
     audit entry.
   - Approving a new note or template version supersedes the previously approved one.
4. **Points of effect re-check approval:**
   - An `outbox` insert requires an approved, queued message.
   - A `sms_mock_outbox` insert requires an approved SMS message that passed the gate and uses a
     current, PHI-free template.
   - `record_gate_result` blocks a template render whose version is no longer current.
   - A document can't be filed while any of its extracted fields is pending.

Per-turn template replies have no per-message human approval (design doc §6).
`queue_patient_message` copies the **template version's** approver after checking that the
version is approved and current.

**Approver roles.** Clinician for every clinical approval, including templates. Templates can be
rejected by a clinician or an admin. A two-person "admin + clinician" sign-off for templates is
deferred to Phase 5.

### 5. Escalations (rule 2, H10)

- `escalations` and `escalation_resolutions` are append-only. Triggers block UPDATE, DELETE and
  TRUNCATE for every role, and no service role holds those grants.
- A resolution is a **new row** with a reason. It is created only by `resolve_escalation`, which
  requires an active clinician session. A trigger re-checks the clinician role and the reason
  even for direct inserts. One resolution per escalation; the escalation row never changes.
- `escalation_status` is a view that derives `is_open`.

### 6. Audit log (rule 4, H15)

- **Append-only.**
  - Service roles hold INSERT only (not even SELECT).
  - Triggers block UPDATE, DELETE and TRUNCATE for everyone.
- **Hash chain.** A BEFORE INSERT trigger, under an advisory lock, assigns:
  - `seq` (gap-free)
  - `occurred_at`
  - `prev_hash`
  - `hash = sha256(prev_hash || canonical(row))`

  The canonical form is length-prefixed fields (`<len>:<value>;`, NULL = `~;`).
- **Independent verification.** `scripts/audit/verify_chain.py` recomputes the chain in
  Python, without trusting the database function. It reports gaps, `prev_hash` mismatches and
  hash mismatches, with seq numbers only.
- **Limit.** Deleting the newest rows (a truncated tail) can't be detected from the table alone.
  Phase 13 anchors the head hash outside the database and schedules the verifier job.
- **AI entries.** An `actor_type = 'ai'` entry requires `model_id`, `prompt_version` and
  non-empty `source_links` (CHECK).
- **No free text.** Reasons are stored on the artifact row; the audit entry stores their SHA-256.

### 7. Backend, auth and driver

- **FastAPI skeleton** (`services/api`):
  - Settings come from `deploy/.env`.
  - Async SQLAlchemy engine as `clinic_app`.
  - `/health` reports DB and Valkey separately: Valkey down = `degraded`, not down.
  - Alembic migrations are SQL-first (`migrations/sql/`).
- **Auth:**
  - argon2id (argon2-cffi defaults).
  - Opaque 256-bit session tokens. Only their SHA-256 is stored, in `auth_sessions` in
    **Postgres** (not Valkey), because the database functions must resolve the actor from them.
  - 8 h TTL; logout revokes the session.
  - RBAC through `require_roles(...)`.
- **Logging (H11-C6).** `log_event` accepts only ids, hashes, codes, counts and timings, and drops
  any other value. The access log records route templates, never raw paths or query strings.
  Third-party loggers that print URLs (`httpx`, `httpx2`, `httpcore`, `uvicorn.access`) are
  silenced.
- **Driver: psycopg 3 instead of asyncpg (owner-confirmed 2026-12-01; ADR 0006 amended).**
  - Why: one driver covers async (backend), sync (Alembic, operator scripts) and tests.
  - Cost: psycopg is **LGPL-3.0**. It's used unmodified as an installed library (recorded in
    `docs/licences.md`).
  - Reverting means asyncpg (Apache-2.0) for the backend, plus a second, sync driver for
    Alembic and scripts.

### 8. Schema

Tables: `roles`, `users`, `auth_sessions`, `patients`, `providers`, `schedules`, `slots`,
`appointments`, `waitlist`, `encounters`, `notes` + `note_versions`, `documents` +
`extracted_fields`, `orders`, `results`, `triage_results`, `follow_ups`, `referrals`,
`templates` + `template_versions`, `patient_messages`, `outbox`, `sms_mock_outbox`,
`escalations` + `escalation_resolutions`, `consents` (append-only events), `audit_log`, and the
config tables `artifact_types` and `artifact_transitions`. The `vector` extension is installed;
the FAQ tables come in Phase 5/6.

Constraints:

- **Synthetic data only:** `patients.synthetic` must be true (CHECK) and the MRN must match
  `^SYN-` (rule 6).
- **No PHI in SMS:** an SMS template must have `phi_level = 'none'` (CHECK, ADR 0008).
- **No cross-patient links:** composite foreign keys tie note versions and extracted fields to
  the same `patient_id` as their parent (H05).

### 9. Seed-only path is a separate profile (amendment, Phase 3, owner decision 2026-12-01)

`clinic.seed_transition` (ADR 0011) bulk-approves artifacts for the synthetic population. It is
operator-only, but it is still a second privileged approval path next to `clinic_transition`.
**It must not exist in a production database at all.**

- **Production profile = `alembic upgrade head`, nothing else.** No file of the migration chain
  (`services/api/migrations/sql/`, `versions/`) creates the function. Migration `0002` no longer
  contains it; the new migration **`0004`** drops it from databases migrated before the split.
  `0004` down is a no-op: the chain never re-creates it.
- **Seed profile** = `services/api/migrations/seed/seed_transition_up.sql` (idempotent,
  `CREATE OR REPLACE`; `seed_transition_down.sql` removes it). Applied only by
  `scripts.db.bootstrap.apply_seed_profile` (`--seed-profile` flag), by the population generator
  before loading, and by the test fixtures for dev/test databases.
- **Refused in production.** `CLINIC_DEPLOY_PROFILE` (`dev` | `test` | `production`, default
  `dev`, in `deploy/.env`). `apply_seed_profile` raises `SeedProfileRefused` before connecting
  when it is `production`.
- **Tests** (`tests/db/test_seed_profile.py`, safety-marked):
  - static: no production-chain file creates `seed_transition`; only the seed file does
  - dynamic: a fresh database migrated to head has no `clinic.seed_transition`; applying the
    profile adds it, removing it takes it away
  - production profile refuses the seed profile
  - a pre-split database (at `0003` with the function) loses it at `0004`
- Unchanged: the function's guards and grants (no EXECUTE for any service role,
  `tests/db/test_seed_path.py`).
- **Not yet:** the production profile setting is checked in Python only. A database-level marker
  (refuse to install on a database tagged production) can be added in Phase 16 with the deploy
  scripts.

## Consequences

- **The database refuses** unapproved effects, escalation downgrades and audit edits, whatever
  code path is used. A superuser can still disable triggers, and the hash chain then exposes it.
  The CHECK constraints hold even with triggers disabled.
- **Approvals need a live session token.** Approving from scripts or the worker is impossible by
  design.
- **New artifact types** need a CHECK block, an `artifact_guard` trigger and rows in
  `artifact_types` and `artifact_transitions`.
- **Roles are cluster-wide** and survive `alembic downgrade base`.
- **Open items:**
  - Phase 5: slot-type allowlist (H04-C2), two-person template approval, urgency floor (H02-C2).
  - Phase 6: version-hash re-check at every effect point (H09-C2).
  - Phase 13: head-hash anchoring and the scheduled verifier job (H15-C2).
  - Phase 16: internal network.
- The backend image isn't built yet: its first build downloads `uv` and the wheels.

## Evidence

- `uv run pytest`: 176 passed, 62 skipped (Phase 3+ placeholders), 2026-12-01.
- Safety: `uv run pytest -m safety`: 13 passed (H09-C1, H09-C3 ×8 artifacts, H10-C1, H11-C6,
  H15-C1, H15-C2).
- Peak memory during the test run (`memory.peak` from the container cgroup, which includes page
  cache):
  - `clinic-postgres`: 175 MiB of 1536 MiB
  - `clinic-valkey`: 9 MiB of 256 MiB
  - Backend process (uvicorn, 100 `/health` requests, `VmHWM`): 132 MiB of the 768 MiB line
