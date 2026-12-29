# ADR 0041: Seamless calls: specialties, short opening, silent calls, specific questions

- **Status:** Accepted (owner brief 2026-12-29); two points are open (see "Open for the owner")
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

Migration 0028 adds only constraint values: offer kind `clarify_heard`, event kind `silent_end`.

## Options considered

1. **One template "Did you say {day}?"** Rejected: a call template for an unverified caller has no
   slots (safety test H12-C4), and the text would depend on what the caller said.
2. **Accept "one" / "ایک" as spoken consent.** Rejected: noise is often transcribed so.
3. **Accept a doubtful "yes" on a read-back.** Rejected: the wrong-action rate must stay 0.

## Open for the owner

Both are blocked by an existing safety test. Rule 7: not worked around.

1. **Urgent notice v2** ("In an emergency, call 1122 or 115."):
   `test_urgent_review_notice_never_carries_the_emergency_numbers` forbids those numbers in it.
2. **Timeout of the understanding call.** It takes about 1.9 s on the shared 30B; the client gives
   2.0 s per attempt. Under any extra load it is cut off, retried and cut off again, the circuit
   breaker opens, and calls go to "AI unavailable". One attempt of 4 s inside the same 5 s
   deadline would fix it. `test_h18_c5_safety_attempt_timeout_per_channel` pins the 2 s.

## Consequences

- 26 new templates need approval. Until then each falls back to an approved one.
- The callback queue has a new reason: "The caller went silent".
- The Urdu of the new templates needs a native speaker.
- The tail rule in §3 rests on fake audio in tests only; it needs the owner's call test.

## Evidence

- Unit tests at state-machine level, EN / UR, voice and keys, also with the AI unavailable:
  `tests/chat/test_adr0041_specialties.py`, `tests/voice/test_adr0041_*.py`,
  `apps/web/tests/owner-adr0041.test.tsx`. No safety test was edited.
- **NLU dev evaluation: NO valid result.** Three runs on 2026-12-29 were INVALID (150, 150 and
  129 of 150 calls faulted; the limit is 2 %). In the third (one request at a time) the 21 answered
  calls took 1.73-1.98 s; the faults were two attempts cut off at 2.0 s each, then the open breaker.
  Accuracy and the wrong-action rate are therefore NOT measured for prompt `call-nlu-30b-v2`.
  The dev examples now also score the kind of doctor (17 new examples).
