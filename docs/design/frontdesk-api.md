# Front-desk API (Phase 6 part 2a, non-AI paths)

- **Status:** v1 (2026-12-07). Contract between the backend (`services/frontdesk/`) and the web
  app (`apps/web`). ADR 0021. All paths are served by the backend; through the gateway they are
  under `/api` (e.g. `GET /api/public/status`). JSON in and out. Times are ISO-8601 with offset
  (UTC from the server); dates are `YYYY-MM-DD`.
- **No AI model is called by any endpoint here** (H13-C1). These paths keep working when every
  model service is down.

## Auth

- **Staff:** `Authorization: Bearer <token>` from `/auth/login` (role `front_desk`; `admin` may
  read). 401 without a valid token, 403 for the wrong role.
- **Patient:** `X-Patient-Session: <token>` from `POST /patient/verify/confirm` (verified, bound to
  one patient id, 30 min). 401 `{"detail": "verification_required"}` without it. Patients do not
  need an account.

## Public (no auth, no PHI)

| Method, path | Body / query | Response |
|---|---|---|
| `GET /public/status` | | `{"assistant": "available" \| "limited", "clinic_phone": "+92…"}` |
| `GET /public/specialties` | | `["dermatology", …]` (codes; the UI translates `specialty.<code>`) |
| `GET /public/providers` | `?specialty=` | `[{"id", "display_name", "specialty"}]` |
| `GET /public/slots` | `?date=YYYY-MM-DD` (required) `&specialty=&provider_id=` | `[{"id", "provider_id", "provider_name", "specialty", "starts_at", "ends_at"}]`, open future slots only, max 200 |

## Identity verification (patient)

| Method, path | Body | Response |
|---|---|---|
| `POST /patient/verify/start` | `{"mrn"?: str, "phone"?: str, "dob": "YYYY-MM-DD", "language": "en"\|"ur", "verification_id"?: str}` (pass the earlier id to ask for a new code on the same verification) | `{"verification_id": str, "status": "challenge_issued" \| "locked" \| "bad_input"}`. The same answer whether or not the details matched. The code goes to the **registered** phone through the gate into the mock SMS outbox |
| `POST /patient/verify/confirm` | `{"verification_id", "code"}` | `{"status": "verified", "session_token", "expires_at"}` or `{"status": "failed" \| "locked" \| "expired"}` |
| `POST /patient/logout` | | 204 |

A wrong code invalidates that code (`failed`): the page offers "send a new code", which calls
`start` again with the same details **and the same `verification_id`**, so failures accumulate.
Three failures lock the verification and the identifier for 15 minutes (`status: "locked"`), the
front desk gets a queue item, and the patient page shows the clinic phone number.

## Patient (verified session)

| Method, path | Body | Response |
|---|---|---|
| `GET /patient/appointments` | | `[PatientAppointment]` (own, upcoming first) |
| `POST /patient/appointments` | `{"slot_id"}` | `PatientBookingResult` |
| `POST /patient/appointments/{id}/reschedule` | `{"slot_id"}` | `PatientBookingResult` |
| `POST /patient/appointments/{id}/cancel` | | `PatientBookingResult` |
| `GET /patient/messages` | | `[{"id", "body", "created_at"}]`: own staff messages that passed the checks (ADR 0022); each showing audited |
| `GET /patient/waitlist` | | `[WaitlistEntry]` (own) |
| `POST /patient/waitlist` | `{"specialty"?: str, "provider_id"?: uuid, "earliest": date, "latest": date}` | `WaitlistEntry` |
| `POST /patient/waitlist/offers/{offer_id}/accept` | | `PatientBookingResult` (button in a verified web session) |
| `POST /patient/waitlist/offers/{offer_id}/decline` | | `WaitlistEntry` |

`Appointment = {"id", "slot_id", "provider_id", "provider_name", "specialty", "starts_at", "ends_at", "status": "booked"|"cancelled"|"completed"|"no_show", "booked_via"}` (staff endpoints)

`PatientAppointment = {"id", "slot_id", "provider_id", "provider_name", "starts_at", "ends_at", "location": {"en", "ur"}, "status"}`:
administrative fields only (owner decision 2026-12-07, H12-C3, ADR 0022 §2). Never specialty,
`booked_via`, reason codes, notes, results or diagnoses. `PatientBookingResult` is
`BookingResult` with a `PatientAppointment`.

`BookingResult = {"appointment": Appointment, "confirmation": {"sent": bool, "text": str|null, "sms_sent": bool}}`
`confirmation.text` is the gated render of the approved template `booking.appointment_confirmed`
(web channel). If the gate blocks it, `sent` is false, `text` is null and the UI shows its own
generic "booked" string; the booking itself stands.

`WaitlistEntry = {"id", "specialty"|null, "provider_id"|null, "provider_name"|null, "earliest", "latest", "status": "waiting"|"offered"|"accepted"|"declined"|"expired"|"cancelled", "created_at", "offer": null | {"id", "slot_id", "starts_at", "provider_name", "expires_at"}}`

Errors: 409 `{"detail": "slot_taken"}` (someone else got it), 409 `{"detail": "offer_not_live"}`
(expired / already taken / declined), 404 `not_found` (also for another patient's appointment),
422 validation.

## Front desk (staff, role `front_desk`)

| Method, path | Body / query | Response |
|---|---|---|
| `GET /frontdesk/schedule` | `?date=` | `[{"provider_id", "provider_name", "specialty", "slots": [{"slot_id", "starts_at", "ends_at", "status": "open"\|"held"\|"booked"\|"blocked", "appointment": null \| {"id", "patient_id", "patient_name", "mrn", "status"}}]}]` |
| `GET /frontdesk/patients` | `?q=` (MRN, name or phone; ≥ 2 chars) | `[{"id", "mrn", "name", "date_of_birth"}]`, max 20 |
| `POST /frontdesk/appointments` | `{"patient_id", "slot_id"}` | `BookingResult` (`booked_via = "front_desk"`) |
| `POST /frontdesk/appointments/{id}/reschedule` | `{"slot_id"}` | `BookingResult` |
| `POST /frontdesk/appointments/{id}/cancel` | | `BookingResult` |
| `POST /frontdesk/appointments/{id}/no-show` | | `BookingResult` |
| `GET /frontdesk/waitlist` | | `[WaitlistEntry + {"patient_id", "patient_name", "mrn", "priority": "emergency"\|"urgent"\|"soon"\|"routine"}]` in offer order |
| `POST /frontdesk/waitlist` | `{"patient_id", "specialty"?, "provider_id"?, "earliest", "latest"}` | `WaitlistEntry` |
| `GET /frontdesk/outbox` | | `[{"id", "to_number", "template_key", "rendered_text", "created_at"}]` newest first, max 100 (mock SMS outbox, ADR 0008) |
| `POST /frontdesk/sms/inbound` | `{"from_number", "body"}` | `{"outcome": "accepted" \| "to_front_desk" \| "no_live_offer"}` (simulated inbound SMS reply) |
| `GET /frontdesk/queue` | | `[{"id", "kind", "urgency": "emergency"\|"urgent"\|"review"\|"info", "reason_codes": [str], "patient_id"\|null, "patient_name"\|null, "created_at"}]` sorted: escalations first by severity, then by urgency, then oldest first. `kind`: `escalation`, `identity_locked`, `outbound_blocked`, `waitlist_reply`, `staff_message_blocked`, (part 2b: `chat`) |
| `POST /frontdesk/messages` | `{"patient_id", "body"}` (1–1000 chars) | `{"id", "status": "sent"\|"blocked", "reason_code", "block_kind": "clinical"\|"unavailable"\|null, "human_authored": true}` |
| `GET /frontdesk/messages` | `?patient_id=` | `[{"id", "patient_id", "author", "body", "status", "reason_code", "block_kind", "human_authored": true, "created_at"}]` |

**Staff messages and rule 1 (owner decision 2026-12-07, ADR 0022).** A staff-written message is
human-authored (never model text) and audited. It is an outbound patient message with
non-template text, so it is sent only if the deterministic detectors (dose, formulary drug names,
diagnostic language, prescription wording) AND guard B (outbound prompt
`safety-classifier-30b-approval-v1`) pass. Clinical content → blocked, `block_kind = clinical`,
console: "Clinical advice must come from a clinician — please phone the patient". Guard
unavailable or failing → blocked, `block_kind = unavailable` (fail closed), console: phone the
patient. A sent message reaches the patient only on the verified web page (`GET
/patient/messages`), never by SMS. Implemented in `services/staff_messages` (outside the non-AI
`services.frontdesk`, H13-C1).
