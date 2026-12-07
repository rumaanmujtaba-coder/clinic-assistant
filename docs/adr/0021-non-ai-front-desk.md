# ADR 0021: Non-AI front desk (scheduling, web identity, waitlist backfill, console)

- **Status:** Accepted (Phase 6 part 2a, built 2026-12-07). **Amended by ADR 0022 (owner,
  2026-12-07):** staff messages now send after detectors + guard B; H12-C3 closed
  (administrative-only patient appointment view); SMS template approval command for the owner.
- **Date:** 2026-12-07
- **Deciders:** Rumaan Mujtaba (Phase 6 part 2a brief, 2026-12-07)

## Context

CLAUDE.md rule 1 requires that the front desk is never unreachable: web booking, the DTMF menu,
transfer to a human and the callback queue must work when every model is down (H13). Part 2a
builds the web half of that with **no AI model**: rule 15 was not triggered, and no model
service was started or called. Constraints that apply: rule 1 (patients get only approved
templates, through the outbound gate), rule 3 (only approved triage results set priority),
rule 4 (append-only audit), rule 5 (SMS only to the mock outbox, ADR 0008), rule 6 (synthetic
data only), ADR 0007 (b) (waitlist backfill), ADR 0013 §8 (identity), ADR 0019 (web app).

## Options considered

1. **Double-booking prevention.** Application check only / Postgres advisory locks /
   **slot row lock (`SELECT … FOR UPDATE`) in the booking transaction, plus the existing partial
   unique index `appointments_one_live_per_slot` as a second line** (chosen; both proven by
   tests).
2. **Patient identity on the web.** Patient accounts with passwords / **the existing
   `IdentityVerifier` (MRN or phone + DOB + one-time code to the registered phone), then an opaque
   30-minute web session bound to one patient id** (chosen; patients need no account).
3. **Staff free-text replies.** Send unguarded because a human wrote them / **record them as
   human-authored and audited, and send them through the gate rules for non-template text, which
   require the runtime model guard** (chosen: rule 1 stage 2 applies to any non-template text on
   any channel; see Consequences).
4. **Waitlist offer hold.** Leave the slot open during the offer / **hold the slot (`held`)
   while one offer is live** (chosen: "one patient at a time", the first valid accept wins).

## Decision

1. **Package `services/frontdesk/`** (no model import; static test H13-C1):
   - `scheduling.py`: `Scheduler.book / cancel / reschedule / no_show`, `Waitlist.join /
     ranked_candidates / offer_next / accept / decline / expire_due / structured_reply`. Every
     action writes an audit entry in its own transaction. A blocked confirmation never undoes a
     booking. No-show only after the start time.
   - `outbound.py`: `PgOutbound`, the gate + sender with Postgres transports. `sms` writes the
     gated message to `patient_messages` (queue → `record_gate_result`) and the mock SMS outbox,
     so the database re-checks the template at the point of effect. `web` returns the rendered
     PHI confirmation to the verified session.
   - `identity_web.py`: wraps `services.safety.identity` (unchanged). A new code after a wrong
     one continues the same verification, so failures accumulate. Three failures lock the
     verification and the identifier for 15 minutes.
   - `api.py`: the contract in `docs/design/frontdesk-api.md` (public, patient, front desk).
2. **Migration 0009:** `waitlist.specialty`; `waitlist_offers` (one live offer per slot, unique
   partial index); `staff_alerts` (append-only front-desk queue items, written by the new
   `PgAlertSink`); `staff_messages` (append-only, `human_authored` CHECK true, gate result
   recorded); `patient_web_sessions` (token sha256 only); `appointments.booked_via` gains `sms`.
3. **Templates (catalog, seed source):** `booking.confirmed_sms`, `booking.rescheduled_sms`,
   `booking.cancelled_sms` and `waitlist.offer_sms`, all `sms`, `phi_level: none`, with only
   clinic, date and time slots (H11-C3). The web confirmation reuses the approved PHI template
   `booking.appointment_confirmed`. In dev/test they are approved through the seed profile
   (`seed_profile_unguarded`, effective only while the seed profile is installed). **In
   production they need the guard B approval run** (owner, ADR 0018 §3).
4. **Slot provenance:** one new mint function, `provenance.slot_time_slots()`, reads a slot's
   start time by id through a registered reader (`SystemDataReader.slot_start`). The caller never
   supplies a value.
5. **Waitlist backfill (ADR 0007 (b)):** a cancellation or reschedule that frees a future slot
   offers it to the first matching `waiting` entry, matched by provider or specialty and date
   window. The order is: open escalation first, then the latest **approved** triage urgency
   (drafts ignored), then waitlist age. The offer is held for 15 minutes. Accept only by web
   button, SMS keyword `1` or DTMF `1` (digits in any script are folded). Anything else goes to
   the front-desk queue (`waitlist_reply`). The deterministic red-flag rules run on that free
   text first, and a hit writes an escalation and an alert at its severity. Decline or expiry
   moves to the next patient. Expiry runs lazily on the relevant reads and on the SMS simulator.
6. **Queue:** `GET /frontdesk/queue` lists open escalations first (by severity), then the other
   items by urgency, oldest first (H17-C3).
7. **Degraded banner:** `GET /public/status` returns `limited` unless `CLINIC_AI_HEALTH_URL` (an
   on-premises URL) answers within 0.5 s. Part 2a has no patient chat, so it is always `limited`.
8. **Deploy:** PyYAML moved from dev to runtime dependencies (the safety core reads its lexicon,
   catalog and config at runtime, so the backend image could not run it before). The backend
   image now copies `datasets/formulary` (public drug names, used by the outbound detectors). The
   rebuild downloaded the locked packages from PyPI at **build** time, not at runtime.
   `scripts/db/seed_frontdesk_e2e.py` (dev/test only) seeds a synthetic Playwright fixture,
   with a generated password in the gitignored `apps/web/.e2e-fixture.json`.
9. **UI (apps/web):** public `/book` (find a slot, verify, my appointments, waitlist with
   accept/decline) and the front-desk console (queue, schedule with book-on-behalf, cancel,
   no-show and reschedule, waitlist, mock SMS outbox with an inbound-reply simulator, staff
   messages). Every string is in en/ur, both themes are supported and Urdu is RTL.

## Consequences

- **Staff free-text messages cannot be sent yet.** They are recorded as human-authored and
  audited, then blocked with `guard.unavailable_non_template_text`, because rule 1 requires the
  runtime model guard on any non-template text and part 2a wires none. The console says "Not
  sent — phone the patient" (design doc §7). **Owner decision needed:** wire guard B as the
  runtime guard for staff text (a model call, so not in a no-AI part), or keep phoning.
- **H12-C3 interpretation (owner).** After verification, `/book/appointments` shows the
  patient's own appointments (provider, date, time) as structured data, not as a template
  render. It is system data with no clinical content. H12-C3 ("PHI only through approved
  PHI-bearing templates") was written for messages, so its placeholder stays open.
- Identity lockout state lives in the backend process. A restart clears pending codes and
  lockouts (residual, H12). It moves to Valkey in Phase 16.
- Not built: front desk switching backfill off or requiring a manual confirm per clinician (ADR
  0007); leaving or cancelling a waitlist entry; queue actions (acknowledge, take over, call) and
  the audited half of H17-C2; a phone number in queue items. These are part 2b or later.
- The UI shows times in the browser's time zone; the API filters by clinic local date (UTC+5).
- Urdu template forms and UI strings need the native-speaker check. Urdu `<select>` options clip
  in Chromium.

## Evidence

- `uv run pytest`: 941 passed, 36 skipped, 1 xfailed (2026-12-07). `tests/frontdesk`: 19
  tests, including 8 connections racing for one slot (exactly 1 booked, 7 `slot_taken`), a
  lock-bypassing duplicate insert refused by the unique index, and 4 concurrent accepts of one
  offer (exactly 1 wins).
- Safety tests implemented (placeholders removed per the hazard-log rule): H05-C1, H05-C2,
  H11-C3, H11-C4, H12-C2, H13-C1, H17-C3. `tests/safety_kit.py` got slot builders for the four
  new SMS templates, so H03-C3 now also checks them. No assertion changed.
- Web: `npm test` 133 passed; `npx playwright test` 62 passed (axe WCAG 2.1 AA, light/dark ×
  en/ur, 0 violations); `npm run test:gateway` 6 passed against the live backend (verify → book
  → SMS in outbox; reschedule; cancel → waitlist offer → accept; lockout; front desk books on
  behalf).
- Live, 2026-12-07: the gate blocked a web confirmation whose seeded provider name contained
  digits (`slot.provider_invalid`). The seed was fixed; the block is the intended behaviour.
