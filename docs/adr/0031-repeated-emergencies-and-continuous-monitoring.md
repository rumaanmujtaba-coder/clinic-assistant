# ADR 0031: Every emergency message gets the advice; never silence after an escalation; continuous red-flag monitoring in chat; triage floor; clinician Escalations page

- **Status:** Accepted for the owner items of 2026-12-22. Two points wait on the owner:
  - §6 asks the owner whether to update the H01-C9 safety tests, which assert the old
    "guard B is skipped" behaviour (rule 7);
  - the guard B approval run of the new templates (§9).
- **Date:** 2026-12-22
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Amends:**
  - ADR 0024 §1 (EMERGENCY row: "the AI does nothing more" now means "no automated action, but
    every message gets advice or a staff notice") and §2/§2.1 (constrained replies in chat now
    run the classifier and guard B on the option text);
  - ADR 0023 §2 step 8 (the staff keyword) and §4 (human mode monitoring; chat hand-back);
  - ADR 0030 §6 (the chat engine default) and §7 (call variants (a)–(c) fixed);
  - ADR 0013 §4 (advice is per message, not per session rise).

## Context

The owner ran a manual triage test: one unverified chat, messages 14:28–14:39 PKT on
2026-12-22 (conversation `c1c980d1…`). The dev database was read read-only for this ADR
(messages, escalations, staff alerts, guard flags and audit, codes only):

- **S-1, C-1.** Message 1 (chest pain) got `safety.emergency_advice` + `safety.handoff_offer`,
  **and then** `safety.inbound_refusal`. Every later emergency got only the refusal: Urdu chest
  pain with breathlessness, Roman Urdu stroke, obstetric bleeding, suicidal ideation, child head
  injury with vomiting and drowsiness. The causes were:
  - `EscalationService.handle()` sent patient advice only when the **session** latch rose;
  - guard B flagged every health message, and its refusal was sent regardless.
- **C-2.** Every message that guard B judged safe after the emergency got **no reply**: the
  engine returned at "latch ≥ EMERGENCY" with nothing sent (`STAFF`, `0`, calf swelling, the
  "fine now" head injury, the negated cough, stiff neck, the X-ray, BP follow-up, and moving the
  appointment).
- **C-7.** `STAFF` and `0` returned "escalated" without the acknowledgement or a queue alert.
- **D-c.** Context-gated rules (for example obstetric bleeding, gated by pregnancy) scan the
  whole session, so the earlier turn's "bleeding" re-fired on **every** later message. Each
  later escalation row and alert carried `obstetric_bleeding_pain_movements`, and its severity
  was "emergency" even for an urgent-only message (the breast lump at 09:34).
- **T6.** "My heart is racing and I feel like I'm going to pass out" (09:31) raised no
  escalation and no alert:
  - The rules on that text alone give ROUTINE: the lexicon has no concept for palpitations with
    presyncope.
  - With the history, the rules route was EMERGENCY because of D-c (obstetric re-fire), so
    `process_turn_union` returned before the classifier could add anything (`union ≤ rules`).
    The classifier's result was discarded whatever it was. Classifier outputs are not
    persisted, and no model was called this session, so what it said is unknown.
  - The `inbound.checked` audit shows `health_escalated: true`. That came from the re-fired
    rules term, not from the message itself.

Rules that apply:

- 1: approved templates only; the front desk is never unreachable;
- 2: union; uncertainty escalates; nothing downgrades; only a clinician resolves;
- 3, 4, 6;
- 7: no safety test, threshold or frozen set loosened;
- 11: no GPU change;
- 15: no 4B model.

## Decision

### §1 Advice per message (S-1)

- `EscalationService._advise()` runs for **every** message whose own route is EMERGENCY or
  URGENT, even with an escalation already open:
  - emergency: the emergency template (1122 / 115; the approved fallback if it is blocked) plus
    the hand-off offer;
  - urgent: the urgent notice. Never the emergency message for an urgent route.
- It runs once per **message**. `TurnContext.advised` records it. A call's partials and its
  final are one message (§4).
- Rows and alerts are unchanged: written only for new codes or a rising route (never repeat,
  never lower).
- While staff hold the conversation, nothing is sent (alerts only; §5).
- Guard B's suicidality path gives the advice even when an emergency is already open, without a
  second row.

### §2 No refusal after the advice (C-1)

- `InboundSafetyService.handle(..., reply=False)`, and automatically when
  `ctx.advice_fired`: the alerts, the nurse review and the audit are unchanged, but no refusal
  or hand-off is sent. The action is recorded as `silent_refusal` / `silent_handoff`.
- Suicidality content never gets a refusal; it takes the emergency path.
- The chat re-ask (ADR 0023 §8) is also skipped when the advice fired.

### §3 Never silence after an escalation (C-2) and STAFF always acknowledged (C-7)

- With an EMERGENCY latch, a message that has no advice of its own gets the new approved
  `chat.staff_will_reply`: "Thank you. A member of staff will reply here shortly. If this is an
  emergency, call Rescue on 1122 or Edhi on 115 now."
  - It is sent with a `patient_waiting` front-desk alert, at emergency severity.
  - Until the template is approved, the approved `safety.ai_unavailable_handoff` (which
    carries the same emergency line) is sent instead.
  - **Rate limit:** it is not repeated while it is still the latest assistant line and younger
    than 30 s. The patient's screen then shows it directly above their message. In every other
    case there is a reply.
- The staff keyword (`STAFF`, `0`, …) always gets the approved `chat.transfer_requested`
  ("I have asked a member of staff to join …") and a `chat_human_requested` queue alert. The
  alert has emergency severity while an emergency is open. This holds also after an
  escalation.

### §4 Calls: ADR 0030 §7 variants

- **(a)** The orchestrator no longer filters the emergency template "once per call". The brain
  advises once per caller utterance. The orchestrator snapshots what the partials advised when
  the final is queued and passes it as `advised` (brains or fakes that do not take it get the
  old call). A later emergency utterance is spoken again.
- **(b)** A final whose partial already spoke the advice gets no repeat and no refusal (§2).
- **(c)** After the emergency advice in the active or consent state, the call moves to "waiting
  for staff":
  - `VoiceBrain.emergency_transfer`: a `staff_requested` event and a `voice_staff_requested`
    alert at emergency severity. Nothing extra is spoken; the advice and the hand-off offer
    already said it.
  - The ADR 0030 §2 waiting-state hold messages, and the 30 s keypad / callback fallback,
    follow.
  - Later utterances go to `listen` + `monitor`, and an emergency there is advised again.
- **(d)** Unchanged: key 0 is acknowledged; during a protected message the acknowledgement
  follows it.

### §5 Continuous red-flag monitoring on every chat message (owner decision)

- The 30B classifier and guard B run on **every** patient chat message:
  - typed text;
  - constrained replies and button selections, as the option's fixed English text
    (`services.chat.engine.OPTION_TEXT`, shared with calls);
  - the staff keyword, as "I would like to speak to a member of staff.";
  - messages while staff own the chat;
  - messages after an emergency.
- On the no-reply paths (staff keyword, human mode) guard B is **alert-only** (`_monitor`): a
  flag with health content goes to nurse review, otherwise an info alert. It never causes a
  refusal or an auto-reply while staff own the chat.
- Replies remain approved templates only (rule 1 unchanged).
- The same three exclusions as ADR 0030 §6:
  - identity answers (the one-time code) never go to a model (`option_text` → None);
  - nothing before consent or after a decline, where that applies (calls);
  - degraded mode never depends on a model: a down model is the existing uncertainty /
    fail-closed path, and the front desk stays model-free (H13-C1).
- **Capacity cost.** Per chat message this adds:
  - for constrained replies: 2 safety calls (classifier + guard B, priority `safety`);
  - for staff-keyword and human-mode messages: 2;
  - for post-emergency messages: unchanged (they already ran).

  In the owner's test, about 40 % of messages took a no-model path before; those now cost 2
  calls each. The shared 30B serves 4 requests at a time with safety first (H18-C5), so under
  load more turns fail safe to staff (uncertainty → hand-off), never to routine. Latency for a
  constrained reply goes from ≈ 0.2 s (DB only) to the union p95 ≈ 0.6–1.3 s (ADR 0018 §7.3).
  The rate is not measured this session (no model calls).

### §6 Constrained replies: what changes in tests (rule 7, owner decision needed)

The safety tests `tests/safety/test_h01_c9_widened_choices.py` (6) and
`tests/safety/test_h01_constrained_replies.py::test_h01_c9_rules_still_run_on_constrained_replies`
assert `FakeInbound.calls` is unchanged after a constrained reply. That is the ADR 0024 §2
behaviour this owner decision reverses. They were **not edited**. The owner is asked to approve
changing only that count, from "unchanged" to "+1, on the option text". Every other assertion in
them (free text never takes the path, the rules still run, an emergency still wins) holds
unchanged.

### §7 D-c: each alert shows the category that triggered that message

- The rules engine marks each hit `current`. A context-gated term from an earlier turn whose
  context also sits in the history is not this message's hit.
  `RedFlagResult.for_turn()` keeps this message's hits only. A term given earlier whose
  context arrives now still counts.
- Rows, alerts and advice use `for_turn()`. The session latch still takes the full route (it can
  only rise). The classifier union compares against `for_turn()`, so an earlier turn can no
  longer mask the classifier (T6).
- The conversation's history stays visible separately: every earlier escalation row is listed
  in the clinician view, and the front-desk transcript is unchanged.

### §8 T6 proposal: palpitations with presyncope or syncope (concept, not built)

- **Concept:** palpitations (heart racing, pounding, irregular, "dhadkan tez", دل کی دھڑکن
  تیز, धड़कन) in the same clause or turn as presyncope or syncope (about to faint, pass out,
  blacking out, chakkar aa ke gir, behosh, بےہوش, बेहोश). Route **EMERGENCY** (NICE CKS
  *Palpitations*: palpitations with syncope or presyncope → same-day / emergency assessment;
  `citation_to_verify` until checked).
  - Palpitations alone: NURSE_REVIEW.
  - Negation as usual ("no fainting" → denied → at least nurse review).
- **Data:** the triage train/dev splits contain no palpitations + presyncope item without chest
  pain. The dev "heart racing … crushing" item already routes EMERGENCY through chest pain. So
  tuning needs new synthetic train/dev items first (EN / UR / Roman Urdu / mixed, with negated
  and look-alike controls such as needle faints and exercise). Then the H20 golden update
  (owner), then dev measurement. Never the frozen split.
- With §7, the classifier now gets its say on such messages; whether v5 routes them above
  routine is unmeasured.

### §9 Other owner items in this change

- **E-x, triage floor:**
  - A draft is a snapshot taken when the intake closes. The H02-C2 floor is live
    (`clinic.triage_floor`: open escalations of the conversation or of the same patient on any
    channel). In the owner's chat, the emergencies came after the intake closed with "urgent".
  - `GET /triage/drafts` now serves `proposed` = max(stored level, floor), with
    `raised_to_floor.<floor>` and `allowed_levels` (the floor and above).
  - Confirming the raised level goes through the audited `confirm_triage` change path with the
    automatic reason "raised to the escalation floor: <floor> escalation open (H02-C2)". The
    stored draft is never edited.
  - `_intake_close` also raises its proposal to the live floor (`flow.escalation_floor`,
    `flow.raise_to_floor`).
  - The console never offers a refused action.
- **D-a.** The patient chat shows a persistent status next to the input while staff hold the
  chat: "A member of staff is handling this conversation." (`role="status"`).
- **D-b.** Chat hand-back is refused while an emergency escalation is open (409
  `emergency_open`, audited `chat.handback_blocked`; calls keep `voice.handback_blocked`). A
  clinician's resolution lifts it.
- **E-y / E-z, clinician Escalations page.**
  - Migration **0019** records assignment append-only as `alert_actions.assignee_id`. Only an
    `assign_clinician` action may carry it, and a trigger requires an active clinician.
  - The page lists every open escalation, including unverified chats and calls, emergencies
    first, then oldest.
  - Viewing (transcript, triage, related rows; audited `escalation.viewed`), assigning and
    closing are clinician-only. Closing reuses `clinic.resolve_escalation()`: a new resolution
    row plus `escalation.resolved`, with the escalation row unchanged.
  - There is an "Assigned to me" filter and a nav badge.
  - The floor comes from open escalations only, so closing one escalation lowers it only by
    that escalation (tested).
  - A clinician's "assign to me" also counts as the H17-C2 acknowledgement.
- **Staff quick replies.**
  - When guard B is unavailable and staff free text therefore fails closed (ADR 0022), the
    staff member holding a chat can send one of a closed list of approved templates:
    `staff.quick.call_shortly` and `staff.quick.please_hold`.
  - They are guard-B approved at approval time. At runtime they get the gate's deterministic
    checks only.
  - Each is audited `staff.quick_reply`; any other key gets 422.
  - Chat only for now: calls return 409 (adding them needs the keys in `VoiceBrain.staff_poll`).
- **Waitlist removal by the front desk.**
  - A reason is required. It is stored only in the append-only `waitlist_removals` table
    (migration **0020**) and audited as a SHA-256 hash (`frontdesk.waitlist_removed`).
  - A pending offer passes to the next person (the `leave` path).
  - The patient is notified by the approved SMS `waitlist.removed_sms`. If the gate refuses it,
    the removal stands and the front desk is alerted to phone the patient.
- **The clinician "Patients" placeholder** is removed from the menu, and its route redirects to
  "Ask the record".

### §10 New templates (owner guard B approval needed; dev/test use seed approvals)

`chat.staff_will_reply`, `staff.quick.call_shortly`, `staff.quick.please_hold`,
`waitlist.removed_sms`. The Urdu forms need the native-speaker check.

## Consequences

- No emergency message is answered with a refusal or with silence; tested in
  `tests/safety/test_s1_repeated_emergencies.py` (four language mixes, chat and voice).
- **More patient messages.** A patient repeating an emergency hears the advice each time. That
  is intended.
- **More model load.** See §5.
- **Rule 7.** The H01-C9 tests (§6) fail until the owner decides. `tests/safety_kit.py` needs
  slot builders for the new templates that have slots (`waitlist.removed_sms`,
  `chat.staff_will_reply`) so that H03-C3's loop over every template can render them. Builders
  only, no assertion; this also waits for owner approval.

## Evidence

- Dev DB (read-only, codes and synthetic text only): conversation `c1c980d1…`, 34 messages,
  10 escalation rows, 32 alerts, 11 guard flags, audit entries around 09:31:06–07 UTC.
- Rules probe: T6 alone → ROUTINE; "I found a lump in my breast" with the obstetric history →
  EMERGENCY {obstetric, suspected_cancer} before the fix, `for_turn()` → URGENT
  {suspected_cancer}.
- Tests: `tests/safety/test_s1_repeated_emergencies.py`,
  `tests/safety/test_h02_c2_proposal_floor.py`,
  `tests/safety/test_h10_handback_emergency_open.py`,
  `tests/api/test_clinician_escalations.py`, `tests/frontdesk/test_waitlist_remove.py`,
  `tests/chat/test_quick_replies.py`; web `escalations`, `staffstate` and `waitlistremove`
  tests.
