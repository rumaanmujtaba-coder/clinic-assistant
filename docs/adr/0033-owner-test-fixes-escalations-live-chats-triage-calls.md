# ADR 0033: Owner manual test 2026-12-23: advice by the message's own content, escalation assignment and closing, ended conversations, unverified intake, call barge-in and language lock

- **Status:** Accepted (owner brief 2026-12-23). Waiting on the owner for:
  - the native-speaker check of the new Urdu strings (the two §6 templates were approved by
    guard B on 2026-12-23: B=safe);
  - the decision in §5 (intake after an emergency).
- **Date:** 2026-12-23
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Builds on:** ADR 0031 and ADR 0032. Neither is undone.
- **Amends:**
  - ADR 0031 §1: advice per message now means by the message's **own** content;
  - ADR 0031 §9: Escalations page ordering and actions; front-desk assignment;
  - ADR 0024 §1 and §3: intake on nurse-review and urgent routes, verified or not; the urgent
    offer for an unverified patient;
  - ADR 0023 §4: staff actions on ended conversations;
  - ADR 0030 §3: barge-in values;
  - ADR 0032 §6: the call language.

## Context

The owner tested on 2026-12-23, 11:17–11:43 PKT (chats `c1c980d1…`, `66a75668…`, `cbd88202…`;
call `71612e41…`), and made two calls at 12:05–12:14 PKT (`12c34f9e…`, `9817e6cf…`). The dev DB
was read read-only: messages, escalations, alert actions, guard flags, call events and audit.

Rules that apply:

- 1: approved templates only; the front desk is never unreachable;
- 2: union; uncertainty escalates; nothing downgrades; only a clinician closes;
- 3, 4, 6;
- 7: no safety test, threshold or frozen set loosened;
- 15: no 4B model; no model was called this session.

## Decision

### §1 A-1: the advice follows the message's own content

**Cause (confirmed).** The rules no longer re-fire (D-c, ADR 0031 §7), but the classifier gets
the last 6 earlier turns as context (`classifier.user_content`). In `c1c980d1…`, at
11:18:55, it routed "Can I move my appointment to next week?" EMERGENCY
(`classifier.suicidal_ideation_self_harm`: the earlier turn was suicidal ideation). The same
happened to "are u listening" and to the STAFF fixed text. In `66a75668…` it routed the cough
message `suspected_cancer` (urgent), from the earlier breast-lump turn. That message got the
urgent notice again, while the 11:39 blood-pressure follow-up got "staff will reply". The model
answers vary with the history, so the two chats differed.

**Fix (`EscalationService._own_message_route`).**

- The union with the history still decides the escalation rows, alerts and latch. That is
  unchanged (rule 2).
- When the classifier raises above this message's rules, there is history, and an escalation at
  that level was already open before this message, the classifier runs **once more on the
  message alone**.
- The advice (emergency template / urgent notice) follows rules (this message) ∪ that result.
  The guard-B health reasons also come from it: the guard's suicidality path would otherwise
  re-send the advice.
- **Uncertainty gives the advice:** an error, timeout, unparseable or low-confidence answer keeps
  the history route for the advice.
- The check is audited as an AI output: `redflag.own_message_checked`, with model id, prompt
  version and source turn (rule 4).
- **Cost:** one extra classifier call, only for post-escalation messages the history pushed up.
- A message that gets no advice of its own after an emergency gets `chat.staff_will_reply`
  (ADR 0031 §3), which carries 1122 / 115.
- Calls use the same engine.
- Safety test `tests/safety/test_a1_own_message_advice.py` (20 cases; four language mixes; chat
  and voice; guard safe and unsafe; uncertainty). Mutation check: with the check off, 14 of the
  20 fail.

### §2 A-8, A-4, A-6, A-7: escalations

- **A-8.**
  - Each row and the View panel have "Assign to me", "Assign to…" (active clinicians from
    `GET /escalations/clinicians`) and "Close with reason".
  - Closing needs a written reason (at least 3 characters) and the clinician role, and uses
    `clinic.resolve_escalation()`: a new row plus `escalation.resolved`, with the escalation row
    unchanged.
  - The table wraps and stacks its actions. Below 960 px of list width (container query) each row
    becomes a labelled card, so no action is clipped.
- **A-4.**
  - **Cause (confirmed):** the front-desk banner sent `{action: "assign_clinician"}` with no
    clinician. The dev DB has 3 such rows today, all with a NULL `assignee_id`.
  - Now the banner asks for a clinician, or "Any clinician" (a NULL assignee, which the 0019
    trigger allows).
  - The assignment is written as one append-only `alert_actions` row plus one audit entry for
    **every open escalation of that conversation**.
  - It shows in "Assigned to", in "Assigned to me" and in the badge. The front desk still cannot
    close (403).
- **A-6.**
  - Order: severity, then **newest** first.
  - Server-side filters: `date_from` / `date_to` (PKT date), `channel`, `verified` and `assigned`
    (`me` / `unassigned` / a clinician id).
- **A-7.**
  - Command: `scripts.db.close_escalations`. It is a dry run by default and needs `--apply` to
    write.
  - Before writing it checks the clinician account (active, role clinician, password typed at
    the prompt, never an argument) and requires a reason.
  - It closes each escalation through `clinic.resolve_escalation()` (one resolution row and one
    audit entry each).
  - It refuses to run under `CLINIC_DEPLOY_PROFILE=production`.

### §3 A-2, A-3: Live chats

- **A-2.**
  - **Cause:** `GET /frontdesk/conversations` listed only conversations **created** in the last
    24 h. Older chats that were active today were hidden (`c1c980d1…`, `cbd88202…`).
  - Now the window is the last activity, and any conversation with an open escalation is always
    listed.
  - Order: severity, then waiting for staff, then triage, then newest activity.
- **A-3.**
  - **Cause:** nothing checked `call_ended` (present for every call) or chat idleness. Staff took
    over call `71612e41…` a day after it ended and sent "hello".
  - "Ended" is derived at read time:
    - a call ends at `call_ended` and stays ended;
    - a chat ends after `CLINIC_CHAT_IDLE_END_MINUTES` (default 30) with no message, and a new
      patient message makes it active again.
  - On an ended conversation, take-over, staff text and quick replies return 409
    `conversation_ended` (audited `chat.staff_action_refused_ended`).
  - The UI shows "Ended" and offers "Call patient" (the verified patient's phone) and "Add to
    callback queue" (`POST /frontdesk/conversations/{id}/callback`, audited
    `frontdesk.callback_added`).
  - Patient and emergency paths are never gated.
- **A-5.**
  - `CLINIC_PHONE` (from `deploy/.env`; compose already passes it) is validated as
    `^\+?[0-9]{7,15}$` after separators are stripped. Otherwise the value falls back to the
    placeholder.
  - Admin Service health shows a warning while the placeholder is in use.

### §4 V-6, V-7: calls

- **V-6 (barge-in while we speak; per language; override `CLINIC_VOICE_AUDIO_CONFIG`).** Reasons
  are in `services/voice/audio_config.py`. The values are starting points and were not measured
  on a noise set.

  | Setting | Before | Now |
  |---|---|---|
  | Threshold | 0.8 | 0.85 |
  | Minimum speech | 400 ms | EN 600 ms, UR 700 ms (sustained; dips ≤ 64 ms allowed) |
  | Energy floor | −35 dBFS | −32 dBFS |
  | Grace at the start of our speaking | none | 1000 ms |
  | Echo tail after our audio | none | 400 ms |

  - Speech in the grace window is "[unclear audio]" (`barge_grace`): the rules run, and the
    classifier and guard B run in the background (alerts). It is never acted on and not answered
    with "please repeat".
  - Protected messages and key 0 are unchanged.
  - The repeated "please repeat" prompts during the identity questions came from unclear finals
    (Whisper turned English speech into Arabic script). Forcing the ASR language is an open
    decision.
- **V-7.**
  - **Causes (confirmed):** calls went through the chat engine's per-message `_lang`, so a
    3-word Latin-script utterance in an English call was answered in Urdu (`9817e6cf…`, 12:13:35).
    Also, `VoiceBrain.consent` never stored the chosen language.
  - Now a call's reply language is `conv.language`, set by the consent choice, key 8 or the
    closed-list phrases only. Chat keeps the per-message choice.

### §5 E-z / T-17, T-15: intake and same-day booking, verified or not

- **Cause (confirmed):** intake never checked verification. It started only from the
  `report_symptoms` intent, and a symptom message with a red flag almost never reached that
  step:
  - an emergency latch ends the turn;
  - guard B flagged it with health content;
  - the first urgent turn returns after the same-day offer.

  In `66a75668…` no `intake_answers` row was written.
- **When intake starts:** when this message's own route is NURSE_REVIEW or URGENT, on chat and
  calls, verified or not. It never starts:
  - on an EMERGENCY latch;
  - in human mode;
  - on a guard-B error;
  - when the conversation already had an intake.
- **The draft:** `triage_results` with `patient_id` NULL and `intake_ref` = the conversation. The
  nurse Triage page shows "Unverified". Once the chat verifies, the draft shows that patient,
  derived from the conversation; the row is never edited. Answers only raise the level (H02-C2).
- **Confirm floor:** `POST /triage/{id}/confirm` refuses a level below the floor derived for that
  patient (409).
- **Order for an urgent message:**
  1. the urgent notice;
  2. the same-day offer: for an unverified patient, `chat.urgent_verify_for_same_day` plus the
     slot button (verify, then book); on calls, `voice.urgent_verify_for_same_day`, then the
     identity questions, then today's times and the read-back;
  3. the intake questions after the booking or on the next non-admin message. With no same-day
     time they start at once.
- A flagged urgent message now also gets the same-day offer. Its refusal is silenced only when
  the intake follows; alerts and nurse review are unchanged.
- **Owner decision needed:** the owner's cough message came after an emergency in that chat. With
  an EMERGENCY latch the AI does nothing more (ADR 0024 decision A), so intake does not start
  there; in a fresh chat it does. Should intake also run after an emergency?
- **Gap:** the database functions `confirm_triage` / `triage_floor` still use the row's own
  `patient_id`. The patient's other-channel escalations count in the API check only. A migration
  is proposed.

### §6 New templates (owner guard B approval; dev/test use seed approvals)

`chat.urgent_verify_for_same_day`, `voice.urgent_verify_for_same_day`. Until they are approved,
chat falls back to `chat.urgent_same_day_offered`, and calls to the old offer (identity asked when
the time is chosen).

## Consequences

- **Fewer repeated emergency messages** after an emergency, at the cost of one extra classifier
  call per post-escalation message the history pushed up. A new emergency the classifier finds
  only with the history still raises its row and alerts. When the message alone does not route to
  emergency, its patient-facing reply is "staff will reply; 1122 / 115".
- **Barge-in is harder.** A caller who speaks in the first second of a prompt is not heard until
  the 8 s re-prompt. Values are to be tuned by ear (override file).
- **Non-safety test assertions changed to the new owner-requested behaviour:**
  - `test_clinician_escalations.py`: newest first;
  - `tests/chat/test_phase8.py`: two urgent cases;
  - `test_orchestrator.py`: two barge mechanics tests set the grace to 0;
  - `test_call_fixes.py`: waits for the echo tail;
  - `test_audio_config.py`: the accepted VAD keys.

  No `tests/safety` file was edited.

## Evidence

Dev DB read-only (codes, timings and synthetic text only). Tests:

- `tests/safety/test_a1_own_message_advice.py`
- `tests/safety/test_t17_unverified_triage.py`
- `tests/api/test_escalation_actions_a4_a6_a8.py`
- `tests/db/test_close_escalations.py`
- `tests/chat/test_live_chats_ended.py`
- `tests/chat/test_t17_unverified_intake.py`
- `tests/safety_core/test_clinic_phone_config.py`
- `tests/voice/test_v6_v7_barge_language.py`
- `tests/voice/test_t15_t17_call.py`
- web: `escalationactions`, `livechats-ended`, `triage`, `chat`
