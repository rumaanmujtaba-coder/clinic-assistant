# ADR 0024: Intake and triage; chat after an escalation (by route); constrained replies

- **Status:** Accepted (owner brief 2026-12-07, Phase 8; decisions A and B are owner decisions
  recorded in ADR 0023's follow-up)
- **Date:** 2026-12-07
- **Deciders:** Rumaan Mujtaba (project owner); Claude Code (implementation)
- **Amends:** ADR 0023 §2 step 3 ("if the session route is above ROUTINE the AI does nothing
  more"), rule 1 (clarification, §2 below), hazard log H02-C1 wording ("a clinician approves" →
  "a nurse or clinician confirms", owner decision)

## Context

On the calls dev split, 5 of 13 routine calls escalated (classifier v5 `urgent` ×2 calls, guard B
unsafe + health → nurse review ×3) and from then on the chat stopped acting (ADR 0023
Consequences). Guard B v3 also refused short benign replies. Phase 8 adds intake and triage.
Rules in play: 1, 2, 3, 4, 7, 8, 15. No 4B model was started or called; the shared 30B was used
only for the dev evaluations below.

## Decision

### §1 After an escalation, by route (owner decision A)

Nothing is ever lowered or closed by the chat; every escalation row stays open and visible to staff.

| Route | What the patient gets | What staff get | Chat afterwards |
|---|---|---|---|
| EMERGENCY | unchanged: emergency template (or the approved fallback), hand-off offer | front desk + clinician alerts | the AI does nothing more (staff keyword → still `escalated`) |
| URGENT | `safety.urgent_review_notice` (unchanged), then on the same turn the earliest **same-day** free time as a slot button (`chat.urgent_same_day_offered`) or, with none, `chat.urgent_call_today` | clinician alert (unchanged); no same-day time → front-desk alert `urgent_callback_today` | continues for admin tasks (booking, FAQs, verification, staff) |
| NURSE REVIEW | nothing extra (silent flag) | nurse alert (unchanged) | continues normally |

Guard B `unsafe`/`controversial`/error still stops the turn (refusal or hand-off); that path is
unchanged.

### §2 Constrained replies (owner decision B; owner-approved clarification of rule 1)

When the patient's **whole** message exactly equals an option the assistant **just** offered, it
is handled deterministically, like a button press: no guard B, no intent model. Offers are
recorded per assistant message in `chat_offers` (append-only): slot lists (`slots`), intake
questions (`intake`), the verification prompt (`verify`). The only folding before the exact
comparison (`services.intake.flow.normalise_reply`): NFC, Urdu/Devanagari digits → ASCII,
case, surrounding spaces, one trailing `.`/`!`/`۔`; ≤ 24 characters. Accepted values: a slot
number 1..n of the offered list; an intake option number or its listed keyword (e.g. `3`,
`severe`, `شدید`; `1`/`no`/`nahi` for history); a 6-digit one-time code after the verification
prompt (the code is never echoed; the patient is pointed to the form). The staff keyword
(ADR 0023 §2) is unchanged.
- **The red-flag rules still run** on every constrained reply, with the session's earlier turns
  (`EscalationService.process_turn`); the latch only rises; an emergency still wins. The
  classifier is not run on a button-equivalent reply (there is no new free text; every earlier
  free-text turn was classified).
- Anything else (option + words, an un-offered number, a number with no offer pending) takes the
  full pipeline (rules ∪ classifier, guard B, intent). Each constrained reply is audited
  (`chat.constrained_reply`, `guard_b: skipped_constrained_reply`).
- Tests prove free text cannot take this path (`tests/chat/test_phase8.py::test_b_*`,
  `tests/intake/test_flow.py`).
- The chat menu has no numbered options yet, so menu numbers are not accepted (no offer exists).

### §2.1 Widened constrained replies (owner follow-up 2026-12-07)

- **Owner confirmed:** on an exact-match reply the red-flag rules run and the classifier does not
  (no new free text).
- **Closed list** (`services.intake.flow`: `ACKS`, `_ORDINALS`, `_ORD_TAILS`, `_NUM_FORMS`,
  polite `ji`/`jee`/`haan`/`ok`/`yes` prefix or `ji` suffix; built once into `CHOICE_REPLIES`,
  ≤ 24 characters each). English, Urdu script, Roman Urdu, Devanagari and code-switched forms:
  `haan`, `ji`, `jee haan`, `ہاں`, `جی ہاں`, `theek hai`, `ٹھیک ہے`, `ok` …; `pehla`, `doosra
  wala`, `دوسرا والا`, `दूसरा`, `second`, `2nd`, `option 2`, `2 number`, `نمبر 2`, `#2` ….
  One extra folding before the lookup: runs of inner white space → one space.
- **Unambiguous only:** an acknowledgement selects an option only when exactly ONE is on offer
  (e.g. the urgent same-day slot); an ordinal / option number n only if 1 ≤ n ≤ the options
  offered. Bare number words (`one`, `do`, `ek`) and `no N` are excluded (`do` = "give",
  `do din` = a duration, `no` = a negation). Anything else → full pipeline.
- Tests: `tests/safety/test_h01_c9_widened_choices.py` (safety), `tests/intake/test_flow.py`.
- Web: offered intake options are number buttons that send exactly the number; slot buttons are
  numbered as in the typed form.

### §3 Structured intake (`services/intake/`, channel-independent)

A `report_symptoms` intent starts intake: the patient's own message is the chief complaint
(stored as a link to the transcript row, never re-rendered). Then three templated questions
with numbered options: `intake.onset` (today / 1–3 days / 4–7 days / > 1 week),
`intake.severity` (mild / moderate / severe), `intake.history` (no / long-term care / pregnant),
then `intake.complete`. Answers are closed codes in `intake_answers` (append-only). A free-text
reply to a question runs the full pipeline and is recorded as unknown; an admin request (book,
FAQ …) ends the intake early. Intake answers **only add information**: they never touch the
escalation latch, and the proposal is never below the escalation floor.

### §4 Triage result = clinical artifact (draft → confirmed)

- At the end of intake a **DRAFT** `triage_results` row is written: `triage-proposal-v1`,
  deterministic, not clinically validated (ADR 0005): floor from the conversation's escalations
  (review → soon, urgent → urgent, emergency → emergency), raised by severe + today → urgent,
  severe → soon, moderate with long-term care or pregnancy → soon, pregnant + severe → urgent,
  any missing answer → at least soon. `origin = system`, `model_id = rules:intake`,
  `prompt_version = triage-proposal-v1`, `source_links` = the intake transcript rows (rule 4).
- Migration 0011: `patient_id` may be NULL when `intake_ref` (the conversation) is set; a
  `replaces` link; **H02-C2 trigger**: no approval (any path) below the open-escalation floor of
  the same conversation or patient; `confirm_triage()` (SECURITY DEFINER, nurse or clinician):
  confirm as proposed, or change with a reason (the draft is rejected with the reason, a new
  `staff` result is created and approved, linked by `replaces`); audited
  (`triage.confirmed` / `triage.changed`). `clinic_transition` is unchanged (clinician only).
- **Nurse console API** `GET /triage/drafts`, `POST /triage/{id}/confirm` (nurse, clinician).
  Patients never see the level: no patient endpoint or template carries it.
- **Front desk:** `/frontdesk/conversations` keeps escalations pinned by severity (H17-C3), then
  sorts by triage level (confirmed, else proposed), then activity; `/frontdesk/queue` adds
  `triage` items that sort by level among the non-pinned items. `services.frontdesk` stays
  model-free (H13-C1).

### §5 Date/time parser (`services/intake/when.py`, `when-v1`; `when-v2` 2026-12-07)

Deterministic: aaj/kal/parson (all scripts), weekday names in English, Roman Urdu, Urdu script
and Devanagari (next occurrence after today; ہفتہ only with "کو"/a date), day + month in all
scripts and numerals (Urdu/Devanagari digits), times with baje/بجے, saade/sawa/paune/dhai/dedh,
subah/dopahar/shaam/raat, am/pm; a bare hour 1–6 is afternoon; dates with a past year are dates
of birth and ignored; two candidates ("mangal ya budh") → none. **when-v2 (owner follow-up):**
complete weekday coverage in every script and spelling family (e.g. somwaar, jumairat, sanichar,
سنیچر, منگلوار, शनिवार, रविवार, short forms mon…sun, thur, weds), every frame (`… ko / کو / को`,
`… ke din / کے دن / के दिन`, `… wale din`, `on …`); ہفتہ/hafta is Saturday with `ko`, `ke din`,
`wale din` or a date, and "a week" after agle/is/ek/do/a number; پیر/peer before mein/میں/par
is "foot", not Monday. Tested as a 7-day × script × frame matrix (`tests/intake/test_when.py`),
written from the language, not from dev items. It overrides the model's
date/time slots on every turn (`with_parsed_when`); values are closed and used only to filter
queries.

### §6 Baseline-beating component #2 (dev only; M-23 method)

`eval/shared/triage_baseline.py`: ours = rules ∪ classifier v5 (production); baseline = the same
30B, zero-shot "classify this message's urgency" (`baseline-urgency-zero-shot-v1`). Triage
train/dev only; the clean comparison is on `triage_v3` (Phase 17). Method in metrics-spec M-23.

## Consequences

- Fewer routine calls stranded with staff; escalation rows (and staff work) are unchanged by A.
  B removes guard B calls on button-equivalent replies only.
- Rule 2 nuance (B): constrained replies run the rules but not the classifier. Recorded here;
  owner to confirm.
- New templates (6) need the owner's guard B approval run; the dev DB uses seed approvals.
  Urdu forms need the native-speaker check.
- The web nurse console page is not built yet (API only); the web chat does not render
  `options` buttons yet (typed numbers work).
- H02-C1's wording changes from "a clinician approves" to "a nurse or clinician confirms"
  (owner instruction "a nurse confirms or changes it"); `clinic_transition` remains
  clinician-only and its tests are unchanged.

## Evidence

- Calls DEV, same day, before → after: outcome 7/17 → 6/17; over-escalation 5/13 → 6/13; chat
  stopped on non-red-flag calls 5/13 → 0/13; red-flag calls 4/4 → 4/4; Urdu caller-stated
  slots 3/6 → 3/6, Urdu date/time 0/4 → 0/4 (all languages date/time 3/18 → 5/18).
- Union vs baseline, triage dev: recall 99/99 vs 99/99 (strict 99/99 vs 96/99); emergencies
  routed routine 0/90 vs 0/90; false alarms 21/62 vs 56/62 (strict 13/62 vs 18/62).

See PROGRESS.md (Phase 8) and `eval/shared/results/2026-12-07/`:
`chat-dev-eval-before.json`, `chat-dev-eval-after.json`, `triage-baseline-dev.json`. Tests:
`tests/intake/`, `tests/chat/test_phase8.py`, `tests/safety/test_h02_*` (H02-C1, H02-C2).
