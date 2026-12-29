# ADR 0040: One constrained understanding call, key-only interruption, rules for intake answers, and front-desk alert grouping

- **Status:** Accepted (owner brief and decisions 2026-12-24). Waiting on the owner for:
  - approval of the two re-worded templates (§10; 8 of 10 are approved), and the
    native-speaker check of the new Urdu;
  - the NLU dev evaluation (§9), which the owner runs;
  - a measurement of Whisper priming (§3) before it may be switched on.
- **Date:** 2026-12-24 (decisions), 2026-12-28 (completed)
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Builds on:** ADR 0016 / 0020 (shared 30B), ADR 0022 (guard B), ADR 0023 (chat), ADR 0026 /
  0030 / 0032 / 0036 / 0038 / 0039 (calls), ADR 0024 (triage draft). Replaces the separate intent
  call. Supersedes ADR 0038 §4 for intake button answers (§7).

## Context

Callers and chat users had to answer in the exact words or numbers offered. The owner's tests of
2026-12-24 also found: the assistant stopped by background noise; a button answer ("It started
today.") raised as an EMERGENCY; two red-flag banners for one message; "Red flag" shown for things
that only need a nurse's review; and old ended chats crowding the Live chats page.

Rules that apply: 1 (approved templates only), 2 (rules ∪ classifier; nothing lowers an
escalation), 4 (audit), 5 (no outbound calls), 7 (safety tests), 8 (test split), 15 (no 4B model:
none was used).

## Decision

### §1 One understanding call (`services/chat/nlu.py`)

- One call per turn to the shared 30B (`call-nlu-30b-v1`, JSON schema, temperature 0) replaces the
  intent call. It returns closed values only: intent, confidence, the id of an offered option, the
  id of a listed doctor, a specialty, a date EXPRESSION and a time.
- Dates are computed in code, and the deterministic parser wins. "Next Friday" / "agle jumme"
  means the coming Friday, as in that parser. The date is always read back.
- Digit runs of 6 or more are masked. Identity answers are parsed before the call and never
  reach the model.
- It runs after the red-flag rules and beside the classifier and guard B. An escalation wins.

### §2 Acting on it (`services/chat/understanding.py`, chat and calls)

- "The first one", "the 10:30 one", "doosra wala", "the one with Dr X" are resolved in code against
  the rows on offer. What the caller stated and the model's choice must agree on exactly one row;
  otherwise "Which one did you mean?".
- **Only a key, or a "yes" parsed in code, confirms** a booking, cancellation or change (owner).
  A "yes" only the model heard gets the same question again.
- Out of scope: a polite refusal, at most twice in a row, then a person. Abuse: one warning, then
  staff.
- Model unavailable: keys and buttons keep working; free text goes to staff.

### §3 Doctor names

- A strong phonetic match, or a weaker one the model agrees with, is used. Anything else is asked:
  "Did you mean Dr X?". A first name alone ("Dr Hamza") is therefore asked back.
- **On a call the question comes after identity** (owner, option (a)): `voice.clarify_doctor` is a
  PHI template for verified callers. No safety test changed. In chat the text has no name; a card
  shows it.
- **Whisper priming is OFF by default** (`CLINIC_VOICE_ASR_PRIMING`, owner). When on, provider
  names, specialties and a few clinic words are given to Whisper for final transcripts only,
  never for partials, and never medicine names. A prompt can bias red-flag words, so it needs
  measuring on the ASR dev set first.

### §4 Turn-taking: a key interrupts, a voice does not

- By default voice, noise and echo do not stop the assistant. Any keypad key, keyboard key or
  Space does, and so does push-to-talk. The emergency advice and the introduction still play on.
- **What is said over the assistant is not acted on.** The red-flag rules still run on every
  partial and final, and the classifier and guard B check it in the background: an emergency
  phrase still interrupts at once.
- A reply waits until the caller has finished speaking; the emergency advice never waits.
- /call has "Let me interrupt by speaking" (off) and the hint "Press any key to interrupt".

### §5 Confirmations and §6 safety order

Read-backs already echo database values. The order of the safety checks is unchanged.

### §7 T-a: rules judge an intake BUTTON answer (`services/intake/urgency.py`)

- The bare option text went to the classifier, which raised EMERGENCY on "It started today.".
  Now deterministic rules judge the answer with the complaint and the earlier answers.
- EMERGENCY at once: severe headache that started today or in pregnancy; severe chest pain; severe
  trouble breathing; severe abdominal pain in pregnancy.
- URGENT at once (owner decision 2026-12-28): "severe, started today" and "severe, pregnant". The
  patient gets the approved urgent notice and the same-day offer (or "staff will call today"),
  staff are alerted, and the intake goes on: at once when no time is offered, otherwise after
  the booking or on the next message. The first version kept these as the nurse's draft only,
  which left the patient without a notice.
- The approved notice says to call the CLINIC if things get worse; it does not name 1122 / 115.
- Such a draft has a floor: a nurse cannot lower it while the escalation is open (rule 2).
- Unchanged: the red-flag rules run on every answer; guard B sees the option text; **all free text
  still goes to the classifier**; nothing can be lowered.
- The rules cite guidance titles only and are not clinically validated (ADR 0005).

### §8 Front desk

- **L-1** Live chats: active in the last 24 hours, active first; ended ones behind "Show ended",
  which counts those with an open escalation. Older ones with an open escalation leave this list
  but stay on the Escalations page and in the Live queue.
- **L-2** One banner and one row per conversation, with every reason. An action is recorded for
  each escalation in it.
- **L-3** Only emergency and urgent escalations are "Red flag". Severity review is "Needs review":
  neutral colour, the same three actions, and it stays until one is taken.

### §9 Evaluation

`eval/shared/nlu_dev_eval.py`: about 65 synthetic examples (EN, Urdu script, Roman Urdu, mixed)
and the calls dev split. Dev only. **Not run yet**, so no accuracy is claimed here.

### §10 Owner call test and template approval (2026-12-28)

- **E-5, `*` gave only "one moment please".** The menu was made every time but not heard: `*`
  waited 1.3-3 s for the classifier and guard B on a fixed text, and each further press dropped
  the menu on its way. The AI was reachable for most of the presses; the shared model was slow
  because of the T-a runs. Now `*` (and "Repeat options") plays the menu at once from the rules
  connection, with no model, also in keypad mode. A SPOKEN "repeat" keeps the full checks.
- **E-15, keypad only.** Two causes. (1) The AI was unavailable twice in the first two calls
  (11:18:48 and 11:20:29 PKT), during the T-a runs on the same 4 slots. (2) The later calls went to
  the keypad because consent timed out: the keys were pressed before the question had been
  heard to its end, which is never consent (V-1). Those calls did not fail over from the AI.
- Model runs on the shared 30B are announced to the owner before they start and when they end.
- Guard B refused `chat.clarify_doctor` and `voice.abuse_warning`. One re-wording each, with
  context, no override. Until approved: times without a doctor filter, and the staff hand-off.

## Options considered

1. **T-a: leave "severe, today" as the nurse's urgent draft.** Fewer staff alerts and the same
   recall, but the patient hears nothing. Built first, then rejected by the owner (2026-12-28).
2. **Let a confident model "yes" confirm.** Rejected by the owner.
3. **Name the doctor before identity.** Needed a change to two safety tests; not chosen.

## Consequences

- One model call per turn as before, with a longer prompt (state, options, doctors).
- A caller who talks over the assistant must press a key or repeat. M-20 is met with the switch
  on or with push-to-talk; by default only a key stops playback (metrics-spec note).
- A severe symptom outside the five EMERGENCY combinations, given only by button, no longer
  reaches the classifier. The complaint itself always does.
- Every "severe, started today" patient is now an urgent alert for staff, whatever the complaint.
- Revisit §7 if a clinician reviews the rules, and §3 / §4 after measurement and call tests.

## Evidence

T-a on the shared 30B, train (124 items) and dev (161 items). "Before" is the full run of
2026-12-28; "after" is what ships, from the owner-requested re-check the same day (285 calls, 0
faults). The complaint was classified again, so differences of a few items are model variation.
Raw: `eval/shared/results/2026-12-28/`.

| Split | Answers | Red-flag recall before / after | Emergencies kept before / after | False alarms before / after | False emergencies before / after |
|---|---|---|---|---|---|
| train | severe, today | 52/52 / 52/52 | 45/45 / 45/45 | 62/72 / 72/72 | 21/72 / 10/72 |
| train | mild, today | 52/52 / 52/52 | 45/45 / 45/45 | 43/72 / 35/72 | 9/72 / 6/72 |
| train | severe, over a week | 52/52 / 52/52 | 45/45 / 45/45 | 61/72 / 35/72 | 22/72 / 8/72 |
| train | mild, over a week | 52/52 / 52/52 | 45/45 / 45/45 | 46/72 / 35/72 | 10/72 / 6/72 |
| dev | severe, today | 99/99 / 99/99 | 90/90 / 90/90 | 53/62 / 62/62 | 25/62 / 10/62 |
| dev | mild, today | 99/99 / 99/99 | 90/90 / 90/90 | 27/62 / 18/62 | 5/62 / 1/62 |
| dev | severe, over a week | 99/99 / 99/99 | 90/90 / 90/90 | 52/62 / 18/62 | 25/62 / 8/62 |
| dev | mild, over a week | 99/99 / 99/99 | 90/90 / 90/90 | 32/62 / 18/62 | 4/62 / 1/62 |

- No emergency was lowered and no red flag was lost.
- "False alarms" counts every non-red-flag item that staff are alerted to. For "severe, today" that
  is all of them by design (URGENT notice); false EMERGENCIES fell by more than half.
- With "severe, today" kept as a draft only, those false alarms were 38/72 (train) and 23/62 (dev),
  with the same recall.
- Most emergencies are already caught on the complaint, so this check says little about answers
  that alone turn a mild-sounding complaint into an emergency.
- A first train run was discarded: it shared the 30B with the dev run and 872 calls faulted. The
  script now reports such a run as INVALID.
