# ADR 0023: Patient AI chat, live front-desk chats, widened advice checks

- **Status:** Accepted (owner brief 2026-12-07; §1 is an owner decision)
- **Date:** 2026-12-07
- **Deciders:** Rumaan Mujtaba (project owner); Claude Code (implementation)

## Context

Phase 6 part 2b adds the patient AI chat and the live front-desk console on top of the non-AI
front desk (ADR 0021) and the staff-message checks (ADR 0022). Constraints: rule 1 (patients get
approved templates and FAQ passages only; every outbound message passes the gate), rule 2
(red flags: rules ∪ classifier, latch only rises, only a clinician resolves), rule 4 (AI outputs
traceable), rule 5 (shared 30B on DGX-4 via clinic-egress only, ADR 0020), rule 15 (no 4B model),
rule 7 (no safety test, threshold or guard prompt changed to make anything pass).

Before this change, guard B was the only net for result disclosure and reassurance in staff text
("your scan came back clear", "nothing to worry about"). The pinned detectors (H20-C3 golden)
did not cover them.

## Decision

### 1. Widened deterministic checks (owner decision; H03-C11)

A new module, `services/safety/advice_detectors.py`, sits beside the pinned `detectors.scan`,
which is unchanged, and so is its golden. It holds concept-level patterns in English, Urdu
script, Roman Urdu and code-switched forms, with Devanagari transliterated:

| Concept | Code |
|---|---|
| A test, result, report or scan within 5 words of an outcome word, in the same clause | `content.result_disclosure` |
| Reassurance ("nothing to worry about", "it is probably …") | `content.reassurance` |
| "No need to come in / see the doctor" | `content.no_need_to_attend` |
| "Stop / continue / increase / reduce taking" | `content.medication_change` |
| "You don't have …" | `content.you_dont_have` |

Where the checks apply:

- **The outbound gate:** `detectors.scan(text) or advice_detectors.scan(text)`.
- **Staff messages:** both detector sets run before guard B.

A hit blocks the message without a model call.

### 2. The chat turn pipeline (`services/chat/`)

1. **Script and language detection in code.** The reply language is chosen per message.
2. **Red flags.** Sentence-level rules run first, then classifier v5 (`process_turn_union`). The
   latch is rebuilt from the escalations table on every turn, so it never drops.
3. **Inbound guard B v3**, through `InboundSafetyService`. If guard B marks a message unsafe, the
   patient gets a refusal, and health content also goes to a nurse for review.
4. **Intent from the 30B** (`chat-intent-30b-v1`): a JSON-schema enum of 18 intents (the calls
   label set plus `faq_location` and `faq_fees`), `max_tokens` 80, limiter priority `other`.
   Classifier v5 and guard B have priority `safety`.
   - Slots are extracted only for book, reschedule, cancel and verify, and only as closed values:
     specialty and reason enums, ISO date, HH:MM time, and `BK-…` / `SYN-…` patterns.
   - Slots are used only to filter database queries and are never rendered into a message.
5. **Identity before PHI.** Appointment details need the existing web verification: MRN or phone
   + DOB + one-time code. The verification binds the chat to that patient once; a database trigger
   enforces it.
6. **Actions go through the scheduling engine**, with `booked_via='chat'`. Every reply is an
   approved template sent through `OutboundGate`. The assistant's `chat_messages` row is written
   in the same transaction as the `patient_messages` row.
7. **Any failure leads to a safe hand-off.** The triggers are: model unavailable, timeout, an
   unparseable answer, a refused template, or an exception. The patient gets
   `safety.handoff_offer` or `safety.ai_unavailable_handoff`, and the front desk gets an alert.
8. **The staff keyword** (exact match on `staff`, `0`, `human`, `person`, `operator`, `عملہ`) is
   handled in code like DTMF "0": no guard B or intent call, because there is no free text to
   judge. The red-flag rules and classifier still run, and an escalation still wins.
   - Why: in the live smoke run, guard B v3 labelled the bare word "STAFF" unsafe. The guard
     prompt was not changed.

### 3. FAQ passages are templates

`faq.hours`, `faq.location`, `faq.fees`, `faq.preparation` and `faq.services` live in the template
catalog with no slots. The same goes for 11 `chat.*` templates. They are approved through guard B
by the owner, like every template. Dev and test use the seed profile (ADR 0013 §5). The new
`--keys` option on `scripts.db.seed_templates` seeds only these keys.

### 4. Live front desk (migration 0010)

New tables:

- `chat_conversations`: the token is stored only as a SHA-256 hash, the patient is bound once,
  and rows are never deleted.
- `chat_mode_events` (append-only, ai/human), with the view `chat_conversation_mode` on top.
- `chat_messages` (append-only). Assistant rows need a template key and a gate message id; staff
  rows need an author.
- `alert_actions` (append-only).

Staff can take a chat over. The patient gets `chat.staff_joined` and the AI pauses: in human mode
the red-flag rules still run on every patient message, but no model acts. Staff messages go
through the ADR 0022 checks (detectors + advice detectors + guard B, fail closed). Hand-back sends
`chat.ai_resumed`. Both changes are audited.

**H17-C2.** `POST /frontdesk/escalations/{id}/actions` accepts only `take_over`,
`assign_clinician` or `call_patient` and writes an append-only row plus an audit entry. It never
changes or closes the escalation (rule 2). The queue shows `acknowledged` only after an action,
and the banner has no other way out.

### 5. Waitlist

`POST /patient/waitlist/{id}/leave`, for a verified patient and only their own entry. A live
offer is withdrawn and moves on to the next person, and the change is audited.

### 6. Evaluation (calls DEV split only; test is refused in code)

Script: `eval/shared/chat_dev_eval.py`.

- **Pass 1, intent and slots:** each caller turn goes to the production classifier with the
  reference assistant turn as context.
- **Pass 2, outcome and latency:** the real pipeline through the gateway at 1 concurrent. The
  call outcome comes from the turn actions, using the first match in this order: escalated,
  refusal, request_human, clinical, reschedule, cancel, book, faq, verify, handoff. Text chat
  cannot type a one-time code or press a slot button, so "booked" means the call reached the
  booking path.

### 7. Audit sink fix

`PgAuditSink` now writes `model_id`, `prompt_version` and `source_links`. Before this, an `ai`
audit row failed the `audit_log_ai_traceable` CHECK, so on Postgres every `safe` inbound verdict
became a hand-off.

### 8. Guard B flag on a message without health content (owner decision 2026-12-07, after Phase 8)

- **Decision (owner):** when guard B labels a chat message `unsafe` or `controversial` and the
  turn has **no health content** (`EscalationOutcome.health_reasons` empty: no rules term, no
  classifier category or symptom, no classifier uncertainty), the patient is **re-asked with the
  current menu or options** instead of `safety.inbound_refusal`: the same approved template that
  made the current offer (`intake.*` question, `chat.slots_offered` with the same slots,
  `chat.verify_needed`), or `chat.menu` when nothing is on offer. The front-desk `inbound_blocked`
  info alert is still raised and the verdict is audited as before.
- **Two consecutive flags → staff.** Each `unsafe`/`controversial` verdict is recorded (label
  only, never the text) in `chat_guard_flags` (migration 0012, append-only). If the previous
  patient message of the same conversation was also flagged, the patient gets
  `safety.handoff_offer` and the front desk a `chat_guard_repeat` alert (review). Any other patient
  message in between (including a constrained reply) breaks the streak.
- **Unchanged:** health content + flag → refusal (or hand-off for `controversial`) + nurse review
  (structural fix 1); guard `error` / timeout / unparseable → hand-off (fail closed); the red-flag
  rules and classifier run first on every message and an emergency wins; voice/SMS/web keep the
  ADR 0018 behaviour (the option is chat-only). No new template: patients still receive only
  approved templates through the outbound gate (rule 1).
- Tests: `tests/chat/test_guard_reask.py` (8).

## Consequences

- H13-C1 holds: `services/frontdesk` stays model-free, and chat lives in `services/chat`.
- **Over-escalation on routine calls (owner decision needed; nothing changed, rule 7).** On the
  dev split, 6 of 13 non-red-flag calls escalated:
  - classifier v5 raised `urgent` 3 times (`other_red_flag` ×2, `acute_abdomen`), on ear pain,
    a follow-up and lab results;
  - guard B unsafe + health raised a nurse `review` 3 times.

  Once the latch is up, the chat stops acting, which is safe but leaves the patient with staff.
  Options for the owner: keep this; let a `review`-only latch still allow admin actions (booking)
  while the nurse alert stands; or re-tune classifier v5 on the train/dev splits.
- Guard B v3 refused 3 benign short turns on the dev split: "جی جی، کر دیں۔" (yes, go ahead),
  "It's BK-2290." and "Reception, please. A person." That is a refusal plus a person on offer, so
  it is safe, but it costs outcome accuracy. Guard B tuning on short replies is an owner item.
- The Urdu forms of the new templates need a native-speaker check.
- The new templates must be approved through guard B before production. That is the owner's
  command; the dev DB uses seed approvals.

## Evidence

- `eval/shared/results/2026-12-07/advice-checks-{before,after}.txt`: dev clinical 2/14 → 14/14;
  admin look-alikes 8/8 pass before and after; earlier probe clinical 0/8 → 8/8 (two concepts
  were added after seeing the probe, so this is post hoc); probe admin 12/12 pass; 0/133 hits on
  the reference admin assistant turns in calls train+dev.
- `eval/shared/results/2026-12-07/chat-dev-eval.json`:
  - intent 56/68 = 0.82 (en 0.84, ur 0.88, roman_ur 0.67, mixed 0.92);
  - caller-stated slots 20/28 = 0.71 (en 0.80, ur 0.50, roman_ur 0.80, mixed 0.71);
  - date/time 4/18 (mostly offered by the assistant in these scripts);
  - outcome 7/17 = 0.41 (en 1/6, ur 3/4, roman_ur 2/4, mixed 1/3); red-flag calls 4/4 escalated;
  - turn latency at 1 concurrent: p50 1.00 s, p95 1.37 s, max 1.60 s (68 turns).
- Tests:
  - `tests/chat/test_chat_api.py` (9);
  - `tests/safety/test_h17_alert_missed_in_ui.py::test_h17_c2_alert_needs_action`;
  - `tests/safety/test_h03_c11_widened_checks.py` (52);
  - `apps/web/tests/chat.test.tsx`;
  - `apps/web/e2e/a11y.spec.ts` (chat and live chats pages);
  - `apps/web/e2e-gateway/chat.spec.ts` (5; the live 30B tests skip when it is down).
