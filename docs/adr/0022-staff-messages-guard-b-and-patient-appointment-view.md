# ADR 0022: Staff-written messages through detectors + guard B; patients' own appointments as administrative data

- **Status:** Accepted (owner decisions on Phase 6 part 2a, 2026-12-07; built the same day)
- **Date:** 2026-12-07
- **Deciders:** Rumaan Mujtaba
- **Amends:** ADR 0021 (Consequences: staff messages, H12-C3), ADR 0013 §7 (first runtime
  model guard on non-template text), design-doc §3 ("patients see their own PHI only … through
  approved PHI-bearing templates").

## Context

ADR 0021 left three owner decisions open:

1. Staff free-text messages were recorded and audited but always blocked
   (`guard.unavailable_non_template_text`), because rule 1 requires the runtime model guard on
   any non-template text and part 2a wired none.
2. After identity verification, `/book/appointments` showed the patient's own appointments as
   structured data, not as a template render. H12-C3 ("PHI only through approved PHI-bearing
   templates") stayed open.
3. The four new SMS templates need the guard B approval run before production.

**Owner decisions (2026-12-07):**

1. Staff-written messages are sent only after the deterministic checks (dose patterns,
   formulary drug names, diagnostic language) **and** guard B both pass. If flagged, the message
   is not sent and staff see the reason: "Clinical advice must come from a clinician — please
   phone the patient". If the checks are unavailable, fail closed (as before). Human-authored,
   audited.
2. Patients may view their own appointments as plain data **only** after identity verification,
   **only** their own records, **only** administrative fields (provider, date, time, location;
   never notes, results or diagnoses). Close H12-C3 with a test that proves it.
3. The four SMS templates: the owner runs the guard B approval (B only, no `--with-guard-a`).

Rules: 1 (output guard, fail closed), 4 (traceability), 5 (shared 30B on DGX-4 via the proxy
only; no hosted API), 7 (no safety test edited to pass), 15 (no 4B model started or called).

## Options considered

1. **Which guard B prompt for staff text.** The inbound prompt (judges what a *patient* asks) /
   a new outbound staff prompt (needs tuning and a measurement) / **the existing outbound
   prompt `safety-classifier-30b-approval-v1`, verbatim** (chosen: it judges "a message the
   clinic would send to a patient", was measured 10/10 unsafe, 0/5 false positives (ADR 0016
   §9), and is already the stage-1 approval prompt, so runtime and approval verdicts mean the
   same thing).
2. **Where the model-dependent code lives.** Inside `services.frontdesk` / injected into it /
   **a separate package `services/staff_messages`** (chosen). `services.frontdesk` is the
   non-AI front desk; the H13-C1 safety test proves statically that nothing reachable from its
   API imports a model module. Staff messaging is not one of the four non-AI paths (web booking,
   DTMF, transfer, callback queue), so it moves out, and the boundary stays visible in the
   imports. H13-C1 was not changed and still passes.
3. **Delivery channel for a passed message.** SMS (refused: SMS carries only clinic, date and
   time, H11-C3) / wait for the part 2b chat / **the verified patient's web page
   (`/book/appointments`, "Messages from the clinic")** (chosen: behind identity
   verification, own patient only, re-checked at the point of effect).
4. **Patient appointment fields.** Keep the staff model and hide fields in the UI (refused:
   rule "server-side, not only UI") / **a separate closed response model for every patient
   endpoint** (chosen).

## Decision

### §1 Staff-written messages (`services/staff_messages/`)

- `POST /frontdesk/messages` (front desk): `check_staff_text()` runs the deterministic
  detectors first (`services.safety.detectors`: dose patterns, formulary drug names, diagnostic
  language, prescription wording). A hit blocks without calling the model. Otherwise guard B
  (`services.safety.outbound_guard.OutboundGuardB`, shared 30B, `priority=safety`, channel
  `web`) must return an explicit, parsed `safe`.
- Results, recorded in `clinic.staff_messages` (append-only, `human_authored` CHECK true):
  - `pass` → sent;
  - detector hit (`content.*`) or guard B `unsafe`/`controversial` (`guard.not_safe`) →
    blocked, `block_kind = clinical`; staff see "Clinical advice must come from a clinician —
    please phone the patient";
  - guard unavailable (endpoint down or failing its identity pin, provider fault:
    `guard.unavailable_non_template_text`) or any call fault, timeout, queue fault or
    unparseable answer (`guard.error`) → blocked, `block_kind = unavailable`; staff see "The
    safety check is unavailable, so the message was not sent. Please phone the patient."
  - Every block also adds a `staff_message_blocked` front-desk queue item (as before).
- **Audit (rule 4):** the gate decision (`staff_message.gate`, user actor: result, reason,
  block kind, detector codes, guard summary) and, when guard B ran, a separate `ai` row
  (`staff_message.guard_b`) with `model_id` = model @ revision / prompt version,
  `prompt_version`, `source_links = ["staff_message:<id>"]` and the call id. The message, the
  decision and the audit rows are one transaction: no audit, nothing recorded, nothing sent.
- **Delivery:** `GET /patient/messages` returns, for the verified session's patient only,
  messages whose `gate_result = 'pass'` (re-checked in the query at the point of effect); each
  showing is audited (`staff_message.shown`). Never SMS.
- **Guard lifecycle:** `StaffGuardProvider` (in the app's state, wired in
  `services/api/main.py`) builds the client lazily on the first staff message (no model call at
  startup), starts the ADR 0016 §3 identity monitor, and returns no guard while the endpoint is
  unavailable, re-checking a down endpoint at most every 15 s. Unit tests set it to None or a
  fake; no unit test calls a model.
- `services/approval_tool/approve.py` now imports the prompt, version, model id and schema from
  `outbound_guard` (byte-identical; a safety test checks it).
- `Capabilities.patient_non_template_output` stays False: it is about *model-generated* text to
  patients, which stays blocked. Staff text is human-authored.

### §2 Patients' own appointments: administrative data only (H12-C3)

- Every patient appointment endpoint (`GET /patient/appointments`, book, reschedule, cancel,
  accept a waitlist offer) returns `PatientAppointmentOut`: `id`, `slot_id`, `provider_id`,
  `provider_name`, `starts_at`, `ends_at`, `location` (`{en, ur}`: the configured clinic name;
  single site) and `status` (booked / cancelled / completed / no-show). The ids are needed to
  reschedule or cancel; the status is administrative.
- **Not shown:** specialty (it can imply a condition), `booked_via`, reason codes, notes,
  results, triage, diagnoses. Staff endpoints keep the full `AppointmentOut`.
- Only after identity verification (401 otherwise), only the session's patient (another
  patient's appointment is neither listed nor changeable).
- Messages still carry PHI only through approved PHI-bearing templates: the booking
  confirmation shown on the page is the gated render of `booking.appointment_confirmed`.
- Safety test `test_h12_c3_minimal_disclosure` (placeholder replaced): the field set is pinned
  literally; sentinel clinical data for the same patient and appointment (reason code, draft note,
  lab result, triage rationale, provider specialty) appears in no response; cross-patient
  access refused; every patient route returning an appointment uses the closed model. Mutation
  check: adding `specialty` back fails the test.

### §3 SMS templates

Not approved by Claude Code. The owner runs, from the repo root (B only, guard B already
registered, so no `--register-guard-b`; the chat URL comes from `deploy/.env`):

```bash
export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve \
  --approver clinician \
  --keys booking.confirmed_sms booking.rescheduled_sms booking.cancelled_sms waitlist.offer_sms
```

Each item then records "second verdict (A): not run — owner declined/not requested".

## Consequences

- Front desk can write administrative messages again; clinical advice is stopped and routed to
  a phone call. With the shared 30B down or saturated, every staff message blocks (fail closed);
  booking, verification, the waitlist and the queue are unaffected (no model dependency, H13-C1).
- Each staff message costs one 30B call (≈ 0.21 s at low load) in the shared 4-slot queue at
  safety priority (H18-C5).
- **Common-mode note (H19):** in the probe below the deterministic detectors caught **0 of 8**
  clinical staff messages (they are phrased as reassurance or advice without a dose, drug name
  or diagnosis word); guard B caught 8/8. For this kind of text guard B is effectively the only
  net. Widening the detectors (e.g. "no need to come in", "nothing serious", "stop the …") is a
  candidate follow-up for the owner.
- `location` is the clinic name until the record schema has sites. The patient waitlist view
  still shows the specialty the patient chose when joining (not an appointment field).
- Staff text could contain PHI (a human writes it); it is shown only to the verified patient.
  Urdu UI strings added here need the native-speaker check.

## Evidence

- Probe on the shared 30B (DGX-4 via clinic-egress, 2026-12-07, synthetic, fresh texts, not a
  tuning set): `eval/shared/staff_guard_probe.py` →
  `eval/shared/results/2026-12-07/staff-guard-probe.json`. Administrative staff messages
  **12/12 passed**; clinical advice **8/8 blocked** (guard B 8/8, detectors 0/8); faults 0;
  latency ≈ 0.19–0.28 s per check. Small n: indicative only.
- Tests: `tests/frontdesk/test_api.py` (sent → visible only to the verified patient, `ai` audit
  row with model id / prompt version / source link, never SMS; clinical block without a model
  call; guard missing / provider fault / timeout / `error` → blocked as unavailable);
  safety tests `test_h03_c4_staff_message_needs_detectors_and_guard_b`,
  `test_h03_c6_staff_message_guard_failures_fail_closed`, `test_h12_c3_minimal_disclosure`;
  H13-C1 unchanged and passing. Web: Vitest (clinical reason shown; sent; appointments show
  location, never specialty; clinic messages), Playwright + axe (patient messages section).
