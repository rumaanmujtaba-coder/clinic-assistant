# ADR 0030: Voice call fixes from manual testing (keys, no dead air, per-language audio, unclear audio, staff hand-off, callback queue, continuous monitoring)

- **Status:** Accepted (owner items 1-8, 2026-12-22). Values in §3 are starting points; each is
  configurable and needs measuring on recorded noise. `voice.staff_hold` and the Urdu strings
  need the owner's approval run and the native-speaker check.
- **Date:** 2026-12-22
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Amends:** ADR 0026 (§4 barge-in, §5 suspect, §7 keypad, §8 takeover, §11 no silence),
  ADR 0025 §2 (ASR events), ADR 0024 §2 (constrained replies, **calls only**; chat is amended
  by its own ADR in the chat session)

## Context

These came from the owner's manual testing of `/call`:

1. **Key press during the disclosure, then silence.** This is the root cause, from the dev
   database's `voice_call_events` for call `e1f8488f…` (codes only): `disclosure_played` → `barge_in`
   (cancelled 2) → `consent_given` by key at :31.65 → `barge_in` at :32.80 (cancelled 1) → nothing
   until `call_ended` at :37.58. Echo or room sound opened a VAD "turn" and cut the disclosure.
   Key 1 acted correctly and the menu started. A second false barge-in then cut the menu, and no
   final ever followed. Nothing in the orchestrator re-prompted a caller who had gone quiet, so
   the call stayed silent. Two other gaps were found while reading the code:
   - Digits in some states were silently ignored: 3–9 at consent, any key during an identity
     step, any key while waiting for or talking to staff.
   - Key 0 waited on the main brain lock, so it could wait behind a model turn for seconds.
2. **Dead air.** The turn watchdog covered only answered turns in the active state. Waiting for
   staff after key 0 had no timeout, so silence lasted until hang-up. The keypad menu, the
   declined-consent menu and "staff hold the call" had none either.
3. **Urdu mode reacts to background noise.** The VAD had one profile and no energy floor.
4. **Noise and echo became nonsense transcripts** during takeover, for example "It's a very good
   thing." and garbled Urdu. Only Whisper's compression ratio flagged suspect audio.
5. **Staff hand-off.** The Live queue polled every 30 s. Its alert rows had no link to the call
   and no "waiting" marker. `voice_turn_timeout` was missing from "needs staff". There was no hold
   message while waiting.
6. **The Callback queue** was a placeholder.
7. **Emergency-handling bugs** found in chat testing are fixed by a separate session. This
   session must not make them worse.
8. **Owner decision:** every caller turn, spoken or keypad, also runs the 30B classifier and
   guard B. Replies stay approved templates.

Rules that apply: 1 (approved templates only; the front desk is never unreachable), 2 (union;
uncertainty escalates; nothing downgrades), 4 (audit), 5 (offline), 6 (synthetic), 7 (safety
tests extended, none loosened), 11 (no GPU change), 15 (no 4B model involved).

## Options considered

- **Dead air:** (a) a timer per state, written separately for each path. (b) One idle loop that
  looks at the state, playback and last caller input every 100 ms (chosen). It is a single place
  to test, and new states cannot be forgotten: a test asserts that every `State` has a timeout
  path.
- **Barge-in strictness:** (a) gate barge-in in the orchestrator on the event alone. It has no
  probability or energy to work with. (b) Switch clinic-asr's endpointer to a stricter
  per-language "barge" profile while we speak, through a control message on the existing stream
  (chosen).
- **Confidence signals:** (a) a second model or an ASR rescoring pass: new dependency, GPU cost.
  (b) Whisper's own signals, with OpenAI's default thresholds (chosen).

## Decision

### §1 Keys (item 1)

A key is never lost.

- **0** calls staff at once in every state, through the rules brain (its own DB connection), so a
  model turn in flight cannot delay it.
- **Other keys** act at once where interruption is allowed. While a protected message is playing
  (emergency, urgent, AI unavailable), the key is queued and acted on as soon as that message
  ends.

What each key does, by state:

| State | Key | Next prompt |
|---|---|---|
| Consent | 1 / 2 | Consent, in English / Urdu |
| Consent | Other | The disclosure again |
| Active | Any | A constrained reply |
| Active, identity step | Any | That step's prompt again |
| Keypad menu / declined | 1 / 2 | Callback queue entry |
| Keypad menu / declined | Other | The menu again |
| Waiting for staff | Any | The hold message |
| Staff hold the call | Any | Shown in the staff transcript as `[key N]`; the AI stays silent and the staff-reply hold covers the wait |

The turn watchdog (1.5 s "one moment", 6 s to staff) now also covers the keypad and declined
states.

### §2 No dead air (item 2)

One idle loop covers every waiting state:

- **Consent:** existing timer, asked twice, then the keypad menu.
- **Active:** 8 s with no caller input after our last word → `voice.repeat`, then the keypad menu.
  After the emergency advice → staff instead.
- **Keypad menu / declined:** 8 s → the menu again, then staff.
- **Waiting for staff:** `voice.staff_hold` about every 10 s. After 30 s → keypad menu and a
  callback queue entry (`voice_staff_unavailable`).
- **Staff hold the call:** the caller spoke, no staff reply after 8 s → the hold message, once
  per caller turn.
- **A "turn" that never ends** (steady noise): treated as silence after 15 s. clinic-asr also
  closes any turn longer than 20 s.
- **Turn watchdog** (unchanged): the hold message at 1.5 s, staff at 6 s.

### §3 Per-language audio (item 3)

Settings live in `services/voice/audio_config.py`. They can be overridden with the JSON file
named in `CLINIC_VOICE_AUDIO_CONFIG`. Wrong keys or values stop the service at start. clinic-voice
sends the profile to clinic-asr as `{"type": "vad", ...}`. The language's normal profile is used
while the caller has the floor; the stricter barge profile is used while we speak.

| | English | Urdu | Barge (both) | Why |
|---|---|---|---|---|
| Speech probability to open a turn | 0.5 | 0.6 | 0.8 | Silero default 0.5. Noise in Urdu mode turns into plausible Urdu text, so a false turn costs more there. |
| Minimum speech | 250 ms | 300 ms | 400 ms | Silero default 250 ms (was 200). Doors, coughs and clicks rarely give 300 ms of continuous "speech". |
| Silence that ends a turn | 400 ms | 400 ms | 400 ms | Measured setting (ADR 0004). No evidence yet that Urdu needs more; every extra 100 ms is latency on every turn. |
| Frame energy floor | -50 dBFS | -45 dBFS | -35 dBFS | Far-field speech and fans sit around -55 to -45 dBFS after browser noise suppression and AGC; close talk around -30 to -20. |
| Longest turn | 20 s | 20 s | 20 s | Steady noise can never hold a turn open forever. |

### §4 Unclear audio (item 4)

- **Browser.** It requests `echoCancellation`, `noiseSuppression` and `autoGainControl`.
- **clinic-asr finals** now carry:
  - `avg_logprob`: mean token log-probability.
  - `no_speech_prob`: the `<|nospeech|>` probability at the start of the transcript, from one
    extra decoder step, finals only.
  - `duration_s` and `rms_dbfs`.

  A failure to compute any of these leaves it null; the transcript itself is unaffected.

**When a final is "[unclear audio]".** Any one of these marks it:

- clinic-asr's own flag;
- compression ratio > 2.4;
- no-speech probability > 0.6 (Urdu 0.5) **and** average log-probability < -1.0 (Whisper's own
  rule);
- average log-probability < -1.5;
- duration < 0.25 s (Urdu 0.3 s);
- energy below the language's floor;
- speech that started during a protected message we did not cut.

**What happens to an unclear final:**

- It is never acted on: no intent, consent, identity, keypad or staff word.
- The red-flag rules still run on it. They can only raise.
- It is stored with `chat_messages.asr_suspect` (migration 0018).
- Staff see it greyed and italic as "[unclear audio]". The patient view never shows it, and it is
  never part of the turn history.
- The caller is asked again, except while staff hold the call.

**While we speak.** The barge profile means only clear speech into the phone opens a turn,
which is a barge-in.

### §5 Staff hand-off and the callback queue (items 5-6)

**Hand-off (item 5).**

- Key 0 and "staff" use the rules brain.
- Queue alert rows now carry `conversation_id`, `channel` and `waiting_staff`. `waiting_staff`
  means staff were asked since the last mode change, the call is still live and it is still in AI
  mode.
- In Live chats, waiting items sort right after escalations. In the Live queue they are
  **marked, not moved**: the H17-C3 order (escalations, then urgency, then oldest) is a safety
  control, and the first version that moved them failed `test_h17_c3_escalations_pinned_top`.
- The Live queue polls every 5 s and Live chats every 3 s (2 s for an open call). Live chats
  opens `?c=<id>` from the links.
- **Hold message.** New template `voice.staff_hold`: "Please stay on the line, a member of staff
  will be with you shortly." Until it is approved, the gate refuses it and the approved
  `voice.transfer` is spoken instead. It is never silence, and never unapproved text.

**Callback queue (item 6).**

- `GET /frontdesk/callbacks`, front-desk role only, not admin.
- It lists `voice_callback_request` (keypad 1/2) and `voice_staff_unavailable`. The second covers
  nobody taking the call within 30 s, and the caller hanging up while waiting, reason
  `voice.hung_up_waiting`.
- Fields:
  - `phone`: the registered phone of a verified caller; a browser call has no caller number;
  - time;
  - reason;
  - language (from `language_chosen`);
  - a transcript link;
  - status.

  No name and no clinical text.
- Order: emergencies first (alert severity, or an open emergency escalation on the call), then
  oldest first.
- `POST /frontdesk/callbacks/{id}/outcome`: `called_back` / `no_answer` / `done`. It writes
  `callback_outcomes`, append-only (the latest row is the status), plus an audit entry
  `frontdesk.callback_outcome`. "Done" items are hidden unless asked for.

### §6 Continuous red-flag monitoring on calls (item 8)

**Constrained replies on a call (spoken or keypad)** go through `VoiceBrain._constrained_safety`:

1. The red-flag rules run on what was pressed or said.
2. The classifier and guard B run on the **fixed English text of the chosen option**
   (`OPTION_TEXT`, for example keypad 1 on a slot offer → "Yes, please book the appointment time
   you offered.").
3. Guard B handling is the same as on a free-text turn: unsafe gives a refusal or hand-off,
   health content gives nurse review, and two flags in a row give a hand-off. Classifier
   uncertainty escalates (H01-C3).
4. Otherwise the reply is the option's approved template, as before. The audit records guard B's
   label instead of `skipped_constrained_reply`.

**Turns that take a no-model path** are key 0, "staff", and speech while waiting for or talking
to staff. They run `VoiceBrain.monitor` in the background on the main brain:

- the union of rules and classifier (the latch can only rise);
- guard B, alert only: with health content it triggers nurse review; there is no refusal, because
  staff hold the call;
- an emergency it raises is spoken at once;
- an audit entry `voice.monitor`.

**Not run:**

- identity answers (MRN, date of birth, code): identifiers never go to a model;
- before consent or after a decline: no transcript consent;
- keypad mode when the AI is unavailable: the non-AI path must not depend on a model, rule 1 and
  H13-C1.

The chat engine's default `_constrained_safety` is unchanged: rules only. The chat session amends
chat in its own ADR.

### §7 Emergency handling on calls (item 7: not fixed here; not made worse)

- **Fixed, because the new monitor depended on it.** `CallOrchestrator._emergency()` marked the
  emergency as "spoken" on **any** call. That included the empty result of every turn while
  waiting for or talking to staff, so a later emergency template was filtered out unspoken. It
  now marks spoken only when the emergency template is actually in the batch. Test:
  `test_item7_an_ordinary_turn_while_waiting_for_staff_does_not_mute_a_later_emergency`.
- **New in this change.** Silence after the emergency advice now goes to staff, with the
  emergency-severity alert, instead of "sorry, I did not catch that".
- **Call variants for the emergency session**, noticed but not fixed:
  - **(a)** The emergency template is spoken once per call. A **second, later emergency** gets
    alerts but no emergency advice spoken. This is the call form of "later emergencies get a
    refusal".
  - **(b)** The final of the same utterance whose partial raised the emergency still goes through
    the full brain. A guard B flag there can add a spoken `safety.inbound_refusal` after the
    emergency template. This is the call form of "extra refusal after the emergency message".
  - **(c)** After the emergency template and hand-off offer, the call stays "active" rather than
    being transferred. Without the §2 path above, this was silence after an escalation.
  - **(d)** Key 0 / "staff" are acknowledged on calls (`voice.transfer`). During a protected
    message that acknowledgement is spoken after the message, not instead of it.

### §8 Front-desk patient lookup (item 9, added 2026-12-22 by the owner)

A small, read-only page at `/staff/frontdesk/patients`, so the front desk can see who a caller is
before calling back.

- **Search** (`GET /frontdesk/lookup?q=`): by MRN (`SYN-…`, or its digits), phone (the last 9
  digits, so `03xx…` finds `+923xx…`) or name (case-insensitive). At most 20 results. A fixed SQL
  statement is used for each kind of search.
- **View** (`GET /frontdesk/lookup/{id}`): name, MRN, phone, preferred language, upcoming booked
  appointments (time and provider only, no reason code) and open waitlist entries (`waiting` or
  `offered`). There is no clinical data: no date of birth, encounters, notes, results or triage.
- **Front-desk role only.** Admin, clinicians and nurses get 403. The booking patient search that
  already existed (`GET /frontdesk/patients`, which also returns DOB, for front desk and admin) is
  unchanged.
- **Every search and every view is audited.** The actions are `frontdesk.patient_lookup` and
  `frontdesk.patient_viewed`. Search entries record the kind of search, the result count and the
  ids of the patients found. They never record the search text, so a typed phone number or name
  is not copied into the log.
- **Links into the page:**
  - from the Callback queue: "Look up patient" when the alert has a patient (callback items now
    carry `patient_id`), otherwise "Find by phone";
  - from the Live queue: the patient's name.

## Consequences

- No call state can go silent without a test failing (`tests/voice/test_call_fixes.py`, the
  per-state key table and the per-state timeout table).
- **Latency.** Constrained replies on calls now wait for the classifier and guard B (≈0.6-1.3 s
  p95 at one call, latency-budget.md). The 1.5 s "one moment" can now play on keypad replies under
  load. Under the shared 30B's 4-request limit, more call turns fail safe to staff (H18-C5).
- **Live polling.** Five-second and three-second polling of the queue and Live chats adds small
  database load.
- **Signals not verified on the real model.** `avg_logprob` and `no_speech_prob` were not
  measured on the real model in this session (no GPU or model calls). If they come back null, the
  other checks still apply. Verify after the clinic-asr restart.
- **Revisit:** the §3 values on recorded clinic noise (EN/UR), the barge profile against real
  echo, and the hold interval.

## Evidence

- **Root cause:** dev DB `voice_call_events` (codes only), calls `e1f8488f…`, `417c9edf…`,
  `3f5093ea…` (2026-12-22).
- **Tests:**
  - `tests/voice/test_call_fixes.py`: keys in every state, timeouts in every state, the bug
    repro, barge profile, unclear audio, monitor;
  - `tests/voice/test_brain.py`: unclear rows, hold fallback, callback alert, option text to
    classifier and guard B, monitor;
  - `tests/voice/test_callbacks_api.py`;
  - `tests/speech/test_audio_config.py`;
  - `apps/web/tests/callfixes.test.tsx`.
- **Mutation checks:** with the idle loop disabled, 7 of 9 timeout/repro tests fail; with the
  `_emergency` fix reverted, the item-7 test fails.
