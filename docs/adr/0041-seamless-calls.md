# ADR 0041: Seamless calls: specialties, short opening, silent calls, specific questions

- **Status:** Accepted (owner brief 2026-12-29); §7 and §8 decided by the owner the same day
- **Date:** 2026-12-29
- **Deciders:** Rumaan Mujtaba (project owner); implemented by Claude Code

## Context

Ten owner calls on 2026-12-28 / 29 failed too often. Read-only findings (Step 0):

- No free time existed for any doctor in the next 14 days (the last was 28 Dec 20:45 PKT).
  Gynaecology, paediatrics, cardiology, eyes and internal medicine had no doctor at all.
- The opening took about 40 s and ignored keys (26 early presses in 7 calls); its question was
  answered "sorry, I did not catch that" while it was still playing.
- "Yes" written by Whisper as "یس", and "Ji, haan." with a comma, were not in the closed list.
- One call left open made 1,317 staff requests in 5 hours.
- A search that found nothing ("skin, Friday") kept filtering the next, plain request.

Rules 1, 2, 4, 7 and 15 apply. Nothing here changes a red-flag rule, the classifier or guard B.

## Decision

### §1 Kinds of doctor

- `services/chat/specialty_words.py`: a closed English / Urdu / Roman Urdu word list -> one of 11
  specialty codes (ophthalmology is new). The caller's own word wins over the model's code; two
  kinds named = no code. "جلد" counts as skin only next to a doctor word ("جلد از جلد" = soon).
- Nothing free that day: the closest time of each of the nearest days (up to 21 days ahead).
  "Next" continues that list and returns to its start. A failed search is forgotten; a new kind of
  doctor replaces a doctor named earlier, and the other way round.
- Keypad: `voice.specialty_menu_3` (ENT, eyes, bones and joints) between the two K-2 pages.
- `scripts/db/seed_specialties.py`: synthetic doctors ("Dr Demo ...") and free times, dev only,
  refused in production, audited, re-runnable. The times run out after 14 days: run it again.

### §2 Opening, consent, keys

- `voice.disclosure_intro` (one sentence, EN then UR) is never cut. `voice.consent_question`
  follows; any key or Space stops it. 1 is consent once the English sentence was heard, 2 once
  the Urdu one was. Until both templates are approved, the earlier long disclosure is used.
- Speech over our audio, unclear audio and noise never consent. A clear closed-list "yes" /
  "ji haan" does, after the question or after a key stopped it. An unclear answer gets the short
  question again (3 times at most). The 12 s wait does not run while the caller is speaking.
  Why an answer was not used is recorded as codes and numbers, never words.
- Everywhere, a key stops everything except the emergency advice. Before, the urgent notice and
  the AI-unavailable message were kept too; the owner's brief names only the emergency advice.
- The full disclosure stays on screen during the opening.

### §3 Not over the caller

- When our audio ends while the caller is speaking, the next thing we say waits for them.
- Words that start in the last 1.5 s of our audio and go on for 0.8 s after it are a normal turn
  (0.2 s for an answer the step expects). Echo stops when our audio stops. All other speech over
  us stays "[unclear audio]" (ADR 0040).

### §4 Not understood

- First: "Did you say Friday?" / "Did you say a skin doctor?" if the words name exactly one, else
  one general "please say it again". Second: a specific question. Third: the keypad options of
  this step. The question on the line stays open throughout.
- The 20 "Did you say ...?" texts are fixed templates without slots; the value is a date or code
  computed in code and used only after a deterministic yes / key 1.
- An answer the step expects is accepted at lower confidence (average log-probability down to
  -1.5), except on read-backs that book, move or cancel: there a doubtful "yes" is asked again.

### §5 Silent calls and staff requests

- One staff request and one callback-queue entry per call. A second is made only if the call has
  become an emergency, or (staff request) staff have handled the call since.
- Silence: one short "Are you still there?", then the entry, a goodbye, and the line closes. A key
  or a word during the goodbye keeps the call. A call with an emergency is never ended by us; it
  gets a prompt once a minute.

### §6 "Show what the assistant heard" (/call)

Each recognised turn, whether it was unclear and why, and what was understood. Sent only to the
caller's own browser, never logged or stored, answers to identity questions masked, and never
sent when the deployment profile is production.

### §7 Understanding call: 4 s per attempt (owner decision 2026-12-29)

- Only the one understanding call per turn (`purpose="understanding"`) gets 4 s per attempt
  instead of 2 s, on every channel, inside the same 5 s total. Safety calls (classifier, guard B)
  keep their limits, and every other call keeps 2 s.
  `test_h18_c5_safety_attempt_timeout_per_channel` was extended with the owner's permission; none
  of its earlier assertions changed.
- Condition: no dead air. `voice.one_moment` (approved) plays 1.5 s after the final transcript if
  no reply is ready. The 6 s hand-off to staff stays, and is later than the 5 s total.
- **Voice target (M-01, p95 1.2 s from end of speech to first reply audio): NOT met.** Measured 2026-12-29,
  one request at a time (150 calls): p50 1.94 s, p95 2.11 s, fastest 1.56 s, slowest 2.18 s;
  37 of 150 exceeded the old 2.0 s limit. This one stage is already over the whole target, before
  end-of-turn, ASR and TTS. The full turn was not re-measured. So "one moment please" will play on
  nearly every turn that needs the understanding call; keys, plain yes / no and identity answers
  do not use it. A shorter output or prompt is the next lever.
- Cost: a slow understanding call can hold one of our 4 request slots for up to 5 s (before: about
  4 s). A safety call still goes first in the queue, and if it gets no slot in time it fails
  closed as before.

### §8 Urgent notice: v1 stays (owner decision 2026-12-29)

Version 2 ("In an emergency, call 1122 or 115.") is rejected and its safety test is unchanged. The
emergency numbers stay exclusive to the emergency and "staff will reply" messages, so they never
become background noise. Any red flag still gets the emergency advice.

### §9 Clean-up of the loop's requests (dev only, run by the owner)

`scripts/db/close_loop_requests.py`: dry run by default, refused in production, asks for the
account's password. It closes only the repeated `no_response` requests of ended calls that have no
escalation and no emergency alert; the first request of each call stays. Each one gets its own
`callback_outcomes` row ("done") and audit entry; alert rows never change. The live queue hides a
closed `review` staff request, never an emergency one.

Migration 0028 adds only constraint values: offer kind `clarify_heard`, event kind `silent_end`.

## Options considered

1. **One template "Did you say {day}?"** Rejected: a call template for an unverified caller has no
   slots (safety test H12-C4), and the text would depend on what the caller said.
2. **Accept "one" / "ایک" as spoken consent.** Rejected: noise is often transcribed so.
3. **Accept a doubtful "yes" on a read-back.** Rejected: the wrong-action rate must stay 0.

## Consequences

- 26 new templates need approval. Until then each falls back to an approved one.
- The callback queue has a new reason: "The caller went silent".
- The Urdu of the new templates needs a native speaker.
- The tail rule in §3 rests on fake audio in tests only; it needs the owner's call test.

## Evidence

- Unit tests at state-machine level, EN / UR, voice and keys, also with the AI unavailable:
  `tests/chat/test_adr0041_specialties.py`, `tests/voice/test_adr0041_*.py`,
  `apps/web/tests/owner-adr0041.test.tsx`. One safety test was
  extended with the owner's permission (§7).
- NLU dev evaluation at 2 s per attempt: NO valid result. Three runs on 2026-12-29 were INVALID
  (150, 150 and 129 of 150 calls faulted; the limit is 2 %). The 21 answered calls took
  1.73-1.98 s; the rest were cut off at 2.0 s, then the breaker opened.
- **NLU dev evaluation at 4 s per attempt (2026-12-29 07:28-07:33 UTC, `--workers 1`): valid,
  150 of 150 answered.** `eval/shared/results/2026-12-29/nlu_dev.json`, prompt
  `call-nlu-30b-v2`, dev data only:

  | | Result |
  |---|---|
  | Intent, written examples | 71/82 (EN 34/40, UR 18/20, Roman Urdu 16/19, mixed 3/3) |
  | Intent, calls dev split | 42/68 (`verify_identity` is not in the prompt's list) |
  | Reference to an offered option | 19/21 |
  | Doctor | 5/7 (the other 2 are asked back) |
  | Date / time / specialty | 16/16, 1/1, 17/17 |
  | **Wrong action (target 0)** | **1/82** |

  The wrong action: "subah wala" ("the morning one") picked one of two morning times. Also after
  this run: a kind of doctor heard as a "services" question starts a booking.
- **Second run (07:55-08:00 UTC): valid, 150 of 150. Wrong action again 1/82**, a different phrase:
  "the one on Thursday" picked one of two Thursday times ("subah wala" was right). Intent 70/82 and
  42/68, option 18/21, doctor 5/7, date 16/16, time 1/1, specialty 17/17; latency p50 1.90 s, p95
  2.08 s. The model's answers vary between runs, so one run of 0 is not proof of 0.
- **General fix:** only what code finds in the caller's own words (ordinal, time, part of the day,
  day, doctor) narrows the offered options. A detail only the model gave can contradict a choice,
  never make one. A unit test tries every option / time / part / day / doctor the model could
  return for the phrases that must be asked back. A reference with nothing code can check ("that
  one", "the last one", a misheard doctor's name) still rests on the model at high confidence; the
  read-back and the caller's own "yes" follow before anything is booked, moved or cancelled.
- **Third run, with the general fix (08:06-08:11 UTC): valid, 150 of 150. Wrong action 0/82.**
  Intent 70/82 and 42/68, option 18/21, doctor 5/7, date 16/16, time 1/1, specialty 17/17; latency
  p50 1.91 s, p95 2.08 s. The committed `nlu_dev.json` is this run. One run of 0 on dev data is not
  proof of 0. Price of the stricter rule: 5/82 are asked back (3/82 and 4/82 before), including two
  clear ones, "دوسرا والا ٹھیک ہے" ("the second one is fine") and "Dr Qureshi wala slot de dein".

## Template approval (2026-12-29)

Guard B approved 18 of the 26 new templates and refused 8: `voice.disclosure_intro`,
`voice.heard_day_monday` and `voice.heard_spec_` cardiology, dermatology, endocrinology,
gynaecology, internal_medicine, psychiatry. Each was re-worded once, EN and UR, with its booking
context; no override. The first sentence now is "This is the clinic's automated booking assistant,
not a doctor; this call is transcribed." It is longer than the first version, and still never cut.

Until each is approved:
- First sentence: the earlier long `voice.disclosure` (approved) is played, English then Urdu. Its
  English part can't be cut; after that any key stops it. `voice.consent_question` is not used.
- "Did you say ...?" for those seven values: not asked. The call goes to the next approved step:
  "please say it again", then "book, change or cancel?", then the keypad options (or, when a
  numbered list is open, "say the number", then the list again). Clear requests are not affected.

The services read templates from the database, so a newly approved wording is used from the next
message (the first sentence: from the next call), without a rebuild or restart.
