# ADR 0035: Owner retest 2026-12-23 (15:08–15:50 PKT): intake answers, ended conversations, patient "End chat", Escalations filters, nurses on Escalations

- **Status:** Accepted. §5 A-12 server side: the owner approved the rule-7 safety-test change
  described there on 2026-12-23.
- **Date:** 2026-12-23
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Builds on:** ADR 0031, 0032, 0033 and 0034. Nothing in them is undone.
- **Amends:**
  - ADR 0024 §2 (constrained replies inside the intake);
  - ADR 0033 §3 (a third "ended" reason, `patient_ended`) and §5 (resuming an intake);
  - ADR 0023 (the patient may end a chat).

## Context

The owner tested chat and front-desk pages on 2026-12-23 at 15:08–15:50 PKT (chats `0826d721…`,
`07413ba3…`, `f5d43469…`, `746e806a…`, `f6062010…`; old calls `2ee76dc8…`, `486ae560…`). The dev DB
was read read-only: messages, intake answers, escalations and audit.

**Which backend served the test.** The `clinic-backend:dev` image now running was built at 10:55 UTC
(15:55 PKT), after the test. Three behaviours that only the ADR 0033 code has are missing from the
DB during the test window:

- no `redflag.own_message_checked` audit entry anywhere. At 15:25:38 "Can I move my appointment to
  next week?" after an emergency got the emergency advice again: the A-1 bug fixed in 0033.
- no `intake_answers` complaint row for the 15:39 urgent message. ADR 0033 §5 writes that row first.
- staff took over the 22-Dec call `486ae560…` at 15:30 with no 409. ADR 0033 §3 refuses that.

So the test ran on the backend from before commit 5d95a6f (ADR 0033), with the 0033 web build. That
explains T-15 and A-3, and the A-9 filters too: the old API ignored them. A-11 and A-12 are real in
the current code as well.

Rules that apply:

- 1: approved templates only; every outbound message through the gate;
- 2: union; nothing downgrades; only a clinician closes;
- 3, 4, 6;
- 7: no safety test, threshold or frozen set changed;
- 9: migration 0023 and this ADR;
- 15: no 4B model; no model was called this session.

## Decision

### §1 A-11: an intake answer is never replaced by a refusal

**Cause (confirmed, `f6062010…`).** Onset "1" passed. Severity "2" is shown to the models as its
option text "It is moderate." (ADR 0031). With the headache in the history, guard B labelled it
`unsafe` and the classifier found symptoms (`health.classifier_symptoms`). `inbound.handle` then
sent `safety.inbound_refusal` and the turn ended before the answer was stored. No history question
followed, and the intake never finished. Without health reasons the same flag would have re-asked
the same question until the second flag handed off.

**Fix (`ChatEngine._constrained_safety`, chat and calls).**

- An intake option is a health statement the clinic asked for. When guard B labels it `unsafe` or
  `controversial`, the patient is sent nothing from the inbound check (`reply=False`). The flag is
  still stored (`chat_guard_flags`) and alerted, and with health content the nurse review is raised
  as before (rule 2). The answer is recorded and the next approved question (or `intake.complete`)
  follows.
- Guard B **down** (error) is unchanged: hand-off, no answer recorded (fail closed).
- An answer that raises the route to **urgent** is recorded first. Then the urgent notice and the
  same-day offer follow (ADR 0024 decision A; T-15 for an unverified patient). The remaining
  questions come after the booking, on the next message that is not an admin request, or at once
  when nothing is left open (no same-day time).
- An open intake whose question is no longer on offer is resumed on the next message that is not an
  admin request (`_intake_next`, replacing `_intake_unasked`). The deferred first question of ADR
  0033 §5 is the special case.
- An emergency on an answer is unchanged: decision A, the AI does nothing more.

### §2 T-15: no code change; regression on the owner's exact path

On the current code, "I found a lump in my breast" from an unverified patient gets:

1. the urgent notice;
2. `chat.urgent_verify_for_same_day` with the same-day time (booking verifies first), or on a call
   `voice.urgent_verify_for_same_day`, then the identity questions, then today's times;
3. the intake waiting behind that offer.

That holds when the rules fire (`suspected_cancer`), the classifier says nothing and guard B flags
the message: the DB path at 15:39. New tests cover all four language mixes, chat and calls. Both
templates are approved in the dev DB (14:47 PKT).

### §3 A-3: no logic change; the owner's case pinned

ADR 0033 derives "ended" at read time from stored events. That covers conversations that ended
before the fix:

- a call is ended by `call_ended`;
- any conversation is ended after `CLINIC_CHAT_IDLE_END_MINUTES` (default 30) of no messages; a
  call with no hang-up event ends this way.

New tests:

- a call that hung up the day before while staff held it: listed as Ended; take-over, text and
  quick replies get 409; the callback queue works;
- a call with no `call_ended` event: ended by idleness.

Copy change: "No phone number on record" is now "Number not known (the patient is not verified)"
(EN / UR).

### §4 A-10: the patient ends the chat; "Start a new chat"

- **Migration 0023 `chat_end_events`:** one append-only row per conversation (UNIQUE), reason
  `patient_ended`. The service role has SELECT and INSERT only.
- **`POST /chat/conversations/current/end`:**
  - idempotent; audited as `chat.patient_ended`;
  - sends nothing to the patient (no new template);
  - never touches an escalation (rule 2).
- **Staff:** the conversation is Ended with reason `patient_ended` (fourth ADR 0033 §3 state).
  Take-over and sending get 409; "Call patient" and "Add to callback queue" are offered.
- **Patient path never gated:** a later patient message on that conversation is handled normally,
  and the conversation is then live again.
- **Web /book/chat:**
  - "End chat" asks once to confirm ("Keep chatting" cancels);
  - the ended panel shows the clinic phone and "Start a new chat", which drops the chat token and
    starts a **new** conversation;
  - identity verification is unchanged: the verified web session stays in the tab, and the new
    conversation binds the same way as any new chat.

### §5 A-9 and A-12: Escalations page

- **A-9 (web only).**
  - The filters always applied on change; during the test the old API ignored them.
  - The page now shows that each load happened: "Updated hh:mm:ss · N shown" (· filters on). Refresh
    shows a loading state and reloads the list, the open View panel and the clinician list.
  - A slower answer to an older filter can no longer overwrite a newer one (request sequence).
  - "Clear filters" is disabled when no filter is set.
- **A-12, cause (confirmed in code).** The clinician area, and so the Escalations link, includes
  nurses (ADR 0019 §5). But list, view, assign and the clinician picker all require the `clinician`
  role, so a nurse gets 403.
- **A-12, web (done).** The page is role-aware. A nurse sees no "Assign to me", no "Assigned to me"
  filter and no "Close with reason", and gets a note that only a clinician closes. Clinicians are
  unchanged.
- **A-12, server (applied after the owner's approval, see below).** The change:
  - list and view for `nurse` + `clinician`;
  - assign for `nurse` + `clinician`; a nurse must name a clinician (`assignee_required`); the DB
    already rejects a non-clinician assignee;
  - picker for front desk + nurse + clinician;
  - resolve stays clinician-only, in the API and in `clinic.resolve_escalation()`.

  It makes the safety test
  `tests/api/test_clinician_escalations.py::test_only_a_clinician_reads_assigns_or_closes[nurse]`
  fail (`assert 200 == 403` on `GET /escalations/clinician`). That test asserts that a nurse cannot
  read or assign. Rule 7 forbids editing it to make a change pass, so the server part waits for the
  owner. The proposed test change keeps every "nurse cannot close" assertion and moves the nurse's
  read / assign checks into a new positive test. `test_a8_non_clinicians_cannot_assign_or_close
  [nurse]` (not a safety test) would change the same way.

  **Owner-approved rule-7 change (Rumaan Mujtaba, 2026-12-23).** The owner approved the change "so
  nurses can VIEW and ASSIGN escalations, keeping every 'nurse cannot close' check exactly as it
  is". Applied:

  - `test_only_a_clinician_reads_assigns_or_closes` now runs for `front_desk` and `admin` only.
    Its body is unchanged.
  - New safety test `test_a_nurse_reads_and_assigns_but_never_closes`:
    - a nurse lists and views;
    - "assign to me" gets 422 `assignee_required`;
    - assigning to a named clinician succeeds; assigning to a non-clinician (the nurse) gets 422;
    - `/assigned/count` stays clinician-only (403).
  - The close checks are copied verbatim: resolve 403, the escalation still open, the escalation
    row unchanged.
  - `test_a8_non_clinicians_cannot_assign_or_close` drops its `nurse` case. Front desk and admin are
    unchanged.

## Consequences

- An intake finishes even when guard B flags its option texts. Staff still see every flag; the
  patient sees the next question instead of a refusal.
- An intake interrupted by an urgent route or a refusal resumes on the next non-admin message. A
  patient who wants something else gets the question again once, then the intent pipeline as
  before.
- Patients can close a chat cleanly. Staff can tell a closed chat from an idle one and act by phone
  or callback.
- Until the owner decides §5, nurses see the Escalations link but the page shows the API error.

## Evidence

Dev DB read-only (codes, timings and synthetic text only). Tests:

- `tests/chat/test_a11_intake_answers.py` (66: 10 options × 4 language mixes, flagged; × safe /
  controversial; owner sequence; guard down; urgent mid-intake). Mutation check: with the
  `engine.py` change reverted, 54 of the 66 fail.
- `tests/voice/test_a11_intake_answers_call.py` (63, the same on calls).
- `tests/chat/test_t15_rules_path.py` (8).
- `tests/chat/test_live_chats_ended.py` (+5: A-3 pre-fix calls; A-10).
- `tests/db/test_migrations.py` (head 0023).
- Web: `tests/escalations-a9-a12.test.tsx`, `tests/chat-end.test.tsx`.
