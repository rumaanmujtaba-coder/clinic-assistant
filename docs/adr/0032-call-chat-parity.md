# ADR 0032: Calls work like chat: explicit consent, keys never reach the model, noise is never acted on, booking and appointments by call, language switch, staff quick replies on calls

- **Status:** Accepted (owner decision 2026-12-22). Waits on the owner for:
  - the guard B approval run of the 7 new templates (§8);
  - the native-speaker check of their Urdu forms.
- **Date:** 2026-12-22
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Builds on:** ADR 0026 (voice call), ADR 0030 (call fixes), ADR 0031 (repeated emergencies,
  continuous monitoring, staff quick replies). Nothing in ADR 0031 is undone; its call variants
  (a)–(c) are unchanged.
- **Amends:**
  - ADR 0026: the item 6 booking order; the keypad menu now books instead of always calling back;
  - ADR 0030 §1: key table; §4: unclear-audio rules; §5: a callback-list reason;
  - ADR 0031 §9: staff quick replies, chat only until now.

## Context

The owner tested a call on 2026-12-22 15:57–15:59 PKT (`2ee76dc8…`). The dev DB was read
read-only for this ADR: call events, transcript and alerts.

- **V-1.** Consent was given by key 1.03 s into the call: `consent_given {"method":"key"}` at
  10:57:58.46 UTC. That was during the English disclosure, so the owner heard both disclosures
  and then "Please say what you need", without hearing their consent acknowledged.
  - Two more "1" keys arrived at 2.4 s and 4.0 s.
  - The voice service accepts keys only from the web keypad's WebSocket messages, so these were
    key messages from the browser. Whether the owner's clicks or something else sent them cannot
    be told from the server logs (they show only the connection).
  - In other calls that day, consent arrived 0.2–28 s after the call started, always while the
    disclosure was playing. The `disclosure_played` event marks the **start** of playback.
- **V-2.** Each "1" in the active state went to the chat engine as a "constrained reply". No
  offer was open, so it reached the **intent model**, which answered `request_human`, and
  `voice.transfer` was spoken twice.
- **V-3.** Noise was transcribed as "بھائی", "It's a very good part." and "اور اس کی تینجز سے",
  and stored as caller speech.
  - Only "ملکی ہے" was marked unclear (`low_confidence`). So `avg_logprob` **does** arrive from
    the real clinic-asr.
  - Whether `no_speech_prob` arrives is still unproven: no event held it. Every final is now
    logged with its numbers (§3).
- **V-4.** After key 0 the call waited for staff. The caller's clear "I want to book an
  appointment for this Friday" (10:58:52.98) went to the listen-only path. At the same moment the
  30 s fallback spoke the keypad menu, and the keypad menu then only offered a callback.

Rules that apply:

- 1: templates only; the front desk is always reachable;
- 2: union; nothing downgrades an escalation;
- 3, 4, 5, 6;
- 7: no safety test edited; the new V-1 safety test was added;
- 15: no model was called.

## Decision

### §1 V-1 Explicit consent (safety test `tests/safety/test_v1_explicit_consent.py`)

Consent is key 1 / 2, or a whole closed-list answer ("yes", "ji haan", …; unchanged lists).
It counts **only after the consent question has been heard**, meaning the first disclosure
utterance played to its end.

- **A key before that:** recorded as the new call event `consent_early_key` (migration 0021) and
  otherwise ignored. The disclosure keeps playing, so the caller is still being asked; after it
  ends the caller presses again.
- **Speech while the disclosure plays:** never cuts it, and never consents. It may be the call's
  own audio coming back. The utterance is "[unclear audio]" (`over_protected_audio`): the rules
  run, nothing is acted on.
- **"Yes" before the question was heard:** never consent.
- **"No" declines at any time.** That is the safe direction: no AI and no transcript.

### §2 V-2 A key never reaches a model's intent, and only 0 / "staff" transfers

In the active state a key goes through the brain's matcher.

- **A key that answers the open offer:**
  - slot number;
  - intake option;
  - 1 / 2 on a read-back;
  - "change" (1) / "cancel" (2) on an appointment;
  - 9 / "next" for more times.

  It is a constrained reply. The classifier and guard B still run on the option's fixed text
  (ADR 0030 §6 / 0031 §5).
- **Any other key is a keypad-menu choice** (`("menu", …)`), never text for the intent model:
  - **1** book;
  - **2** hear / change / cancel my appointment;
  - **8** the other language;
  - **anything else** asks the open question again, or speaks the keypad menu if none is open.

The orchestrator table, every key 1–9 × every state, is in
`tests/voice/test_call_parity_orch.py`:

| State | Every key 1–9 leads to |
|---|---|
| Consent, before the question was heard | nothing new; the question keeps playing (event recorded) |
| Consent, after | 1 / 2: consent; other keys: the disclosure again |
| Active | a constrained reply, or the menu choice above |
| Keypad, declined | the scheduling engine with **no model** (`VoiceBrain.key_noai`, §4) |
| Waiting for staff | the hold message |
| Staff on the call | shown to staff as `[key N]`; the staff-reply hold covers the wait |

### §3 V-3 Noise is never acted on

`audio_config.suspect_reasons` adds three rules. An unclear final is still: rules run, shown to
staff greyed out, never acted on, the caller asked again (ADR 0030 §4).

- **`low_confidence`: average log-probability below −1.0** (was −1.5). −1.0 is the line at which
  Whisper's own decoder treats a decode as failed and retries at a higher temperature. A call
  cannot retry, so we ask the caller again.
- **`hallucination`:** the whole reply is a phrase Whisper is known to invent from noise, music
  or silence. These come from caption text in its training data: "thank you", "thanks for
  watching", "subscribe", "you", "bye", "شکریہ", "بھائی", "سبسکرائب کریں", … The list is in
  `audio_config._HALLUCINATIONS_RAW`, compared after folding. A caller who really says only
  "thank you" loses nothing: it is never an action.
- **`short_fragment`:** 2 words or fewer (`max_fragment_words`, overridable) is unclear, unless
  the reply is one of:
  - one of the call's closed answers (yes / haan / ji, "pehla", "doosra wala", "next", "staff",
    "keypad", the language-switch phrases, FAQ one-word questions such as "fees", greetings);
  - something containing a digit (identity answers, option numbers);
  - something containing a clinic word (book, appointment, doctor, fees, pain / dard, chest,
    bleeding, اپائنٹمنٹ, ڈاکٹر, درد, …).

  Real one- and two-word answers are always one of these. Noise fragments ("آئے", "ملکی ہے")
  are not.
- **Signals are logged.** Every final logs `voice.asr_final` with `avg_logprob_milli_count`,
  `no_speech_permille_count`, `duration_ms`, `rms_dbfs_count` and the first reason code. These
  are numbers only, never text. They show on the owner's next call whether `no_speech_prob`
  arrives.

### §4 V-4 While nobody has joined, the assistant keeps helping

- **A clear final while waiting for staff:** the call goes back to the active state and the
  request gets a full turn (rules, classifier, guard B, intent). The staff request stays open in
  the Live queue. If the caller hangs up before staff join, it goes on the callback list
  (`voice.hung_up_waiting`).
- **Exception: waiting because of an emergency** (ADR 0031 §4 (c)). The call keeps waiting for
  staff, and later speech is listen + monitor.
- **The keypad menu reached because nobody took the call, or after silence,** is not "AI down".
  ASR keeps listening, and clear speech returns the call to the assistant. With ASR or the AI
  really down, the keypad does not listen (unchanged).

### §5 Booking by call (owner P2)

**Spoken:**

1. "Book for Friday [with a skin doctor | with Dr Areeba Akhtar]".
   - Day and specialty come from the intent. Its date comes from the deterministic EN / UR /
     Roman-Urdu date parser first (ADR 0024 §5).
   - The doctor comes from the clinic's **provider list**: the full name, or the surname alone
     when exactly one active provider has it; ambiguous means no filter, never a guess.
2. **Identity first**: MRN or phone, then date of birth, then the code.
3. Up to **3 free times** are read out, each with day, time and doctor (`voice.slot_choice_1..3`,
   minted from the slot row by `provenance.slot_offer_slots`), then `voice.slots_choose`.
4. "next" / 9 gives the next 3.
5. The caller picks by voice ("the first one", "doosra wala") or key 1–3.
6. **Read-back** (`voice.booking_confirm`). 1 / "yes" books; 2 / "no" reads the times again.
7. Booked through the scheduling engine: the `booking.confirmed_sms` confirmation SMS and
   `booking.appointment_confirmed` spoken, as in chat.

**Nothing free:**

- On the day asked for: `voice.no_slots_that_day`, then the nearest free times within ±7 days.
- Nothing at all: `voice.no_slots`, and the `voice_booking_help` alert, which is now a
  **callback-list** kind with reason "no_slots".

**Keypad (no AI):** 1 books the same way. Identity is by typed digits, times are chosen by keys
1–3 (9 for more), and 1 confirms. `VoiceBrain.key_noai` calls the scheduling engine directly:
**no model**, the ADR 0030 §6 exclusion. A callback happens only on 0 or when nothing can be
booked.

### §6 Appointments, routes, language (owner P3)

- **Appointments.**
  - After identity, the next appointment is read out (as before).
  - **Cancel is read back first** (`voice.cancel_confirm`, PHI template, H12-C3 administrative
    slots): 1 / yes cancels, 2 / no keeps it.
  - Change offers 3 times with the booking read-back.
  - SMS from the scheduling engine, as in chat.
- **FAQ, intake / triage, routes after an escalation, constrained answers, continuous
  monitoring:** already the same engine (ADR 0024, 0030, 0031). The parity table is
  `docs/design/call-chat-parity.md`.
- **Language.**
  - "Urdu mein baat karein" / "English please" (a closed list, the whole reply) or key 8 switches
    the call language at any time after consent.
  - Replies, prompts and the ASR profile follow.
  - Digits and other text without letters keep the conversation's language: `_lang`, a shared
    engine change; chat replies to "1" also stay in Urdu.

### §7 Staff quick replies on calls (owner addition 2026-12-22)

- `POST /frontdesk/conversations/{id}/quick-replies` accepts voice conversations. Before, they
  got 409 `voice_not_supported`.
- It sends on the **voice** channel: the gate renders the approved TTS form.
- `VoiceBrain.staff_utterance` speaks a `staff.quick.*` staff line as a template utterance with
  the approved version and content hash, so the approved template audio plays.
- As in chat: no runtime guard B, audited `staff.quick_reply`.
- The front-desk console shows the quick-reply buttons on calls too.

### §8 New templates (guard B approval by the owner; dev/test use seed approvals)

| Template | Phase |
|---|---|
| `voice.slot_choice_1`, `voice.slot_choice_2`, `voice.slot_choice_3` | phi (provider, date, time: H12-C3 administrative slots; spoken only to a verified caller, as H12-C4 requires for voice templates with slots) |
| `voice.slots_choose` | no slots |
| `voice.no_slots_that_day` | no slot: the day asked for comes from the caller, and slot values never echo caller input |
| `voice.booking_confirm` | phi (as above) |
| `voice.cancel_confirm` | phi |

## Consequences

- **A caller who presses 1 during the disclosure must press again after it ends.** The first
  key is not lost: it is recorded. But the caller hears nothing new until the disclosure ends.
  If that proves confusing, a short approved "please wait for the question" template is the next
  step.
- **More replies are "[unclear audio]"** (short fragments, hallucination phrases, −1.0). A real
  short answer outside the closed lists and clinic words is asked again. The lists are in code
  and can be extended without a threshold change.
- **More model calls** for menu keys in the active state: they now run the classifier and
  guard B on the option text, as for every constrained reply.
- **Booking takes more turns** (identity before the times, a read-back before booking). That is
  intended (owner).
- **Rule 7, owner decisions 2026-12-22 (assertions only, nothing else changed):**
  - `test_h12_c4_verified_caller_reads_cancels_and_changes_own_appointment`: change = 3 times
    read out → "1" gets the read-back → "yes" reschedules; cancel = read-back → "yes" cancels.
    Verified-caller-only, administrative-fields-only and nothing-left-booked are unchanged.
  - `tests/safety/test_h01_c11_voice_call.py`: waits for the disclosure and consent before
    pressing 1 (`_consent`), so the active and emergency cases really reach those states; H13-C5
    asserts each case's intended state before its key-0 check. Every assertion is kept.

## Evidence

- Dev DB read-only: call `2ee76dc8-…` events and messages; consent timings of all 14 calls of
  2026-12-21/22 (0.24–28.34 s after start); `asr_suspect` events of 2026-12-22.
- Tests:
  - `tests/safety/test_v1_explicit_consent.py` (mutation-checked: with the heard check off, 3
    fail);
  - `tests/voice/test_call_parity.py` (Postgres);
  - `tests/voice/test_call_parity_orch.py` (every key × state, V-3, V-4, language);
  - updated `test_identity.py`, `test_brain.py`, `test_call_fixes.py`, `test_orchestrator.py`,
    `test_audio_config.py`;
  - web: `waitlistremove.test.tsx`.
