# ADR 0007: Own features: bilingual after-visit summary and waitlist backfill

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba
- **Note:** requested as "ADR 0005"; renumbered because 0005 is already taken (dataset review).

- **Amended by:** ADR 0034 (2026-12-23): the model drafts only the administrative next steps
  (each cited to a note span or a fact row); dates, names, tests, referrals, follow-ups and the
  next appointment come from the database; each language is its own `draft -> approved` artifact
  in Postgres; the evaluation method is in ADR 0034 §7 and metrics-spec. Waitlist web
  acceptance (b) was already built (ADR 0021).

## Context

Phase 15 adds two features of our own choosing. They must deliver clinic value **without
loosening any safety rule**. Patients get approved content only (rule 1), clinical artifacts go
`draft → approved` (rule 3), and evaluation uses synthetic data with stand-in review (ADR 0005).

## Options considered

1. **Bilingual after-visit summary (AVS)**, clinician-approved. Chosen.
2. **Waitlist backfill** through templates. Chosen.
3. Model-written answers to patient questions. Rejected: this is free-form generated content
   (rule 1).
4. Automatic follow-up booking from notes without approval. Rejected (rule 3).

## Decision

### (a) Clinician-approved bilingual (Urdu/English) after-visit summary

- **Why.** Patients forget verbal instructions, and many read Urdu more comfortably than
  English. A written summary in their language improves follow-through. The clinician reviews it
  in about a minute, instead of writing it.
- **How.**
  - Drafted by the LLM **only from the approved consultation note**, never from the raw
    transcript. Every sentence links to its note span (rule 4).
  - Two parallel versions: English, and Urdu in Urdu script (display form).
  - **Content limits:**
    - It never contains a diagnosis, prescription or medication dose (rule 1). Medication is
      covered by a fixed approved line pointing to the prescription given in person.
    - Allowed: what was done, tests ordered, next appointment and follow-up steps.
    - Every summary includes the approved safety-net template ("when to seek help").
  - **Review.** The clinician sees both versions side by side, with an English back-translation
    of the Urdu. **Each language is approved separately.** A version that isn't approved isn't
    sent.
  - **Delivery** goes through the outbox → output gate (deterministic dose/diagnosis check +
    model guard): in the patient portal after identity verification, or printed at checkout. An
    SMS (mock outbox, ADR 0008) says only "your visit summary is ready", with no clinical
    content.
- **Evaluation** (synthetic notes, Phase 3 split rules; the frozen split is never used for prompt
  iteration):
  1. **Unsupported-claim rate:** sentences with no supporting note span. Target 0.
  2. **Forbidden-content leakage:** diagnosis, dose or prescription reaching an *approved-ready*
     draft past the deterministic check and the guard. Must be 0. This is a safety test.
  3. **Urdu quality:** a native-speaker stand-in rates readability and meaning preservation on a
     rubric, plus back-translation agreement.
  4. **Effort:** edit distance between draft and approved text, and time to approve (stand-in).
  5. **State machine:** an unapproved summary is never sent or shown. This is a safety test.

### (b) Waitlist backfill

- **Why.** A cancelled slot usually goes unused, while waitlisted patients wait longer. Filling it
  helps patients and clinic throughput. It is mostly deterministic, so its safety risk is low.
- **How.**
  - Trigger: a cancellation frees a slot.
  - Deterministic ranking of matching waitlist entries by clinician, slot type and preferences.
    Priority comes **only from approved triage results**. Open escalations are never deprioritised.
  - **Offers use approved minimal-content templates** ("A slot is free at the clinic on Tue
    10:30. Reply 1 to take it within 15 min"), sent to one patient at a time with a hold timer.
  - **Acceptance must be structured**: a button in a verified web session, the SMS keyword `1` (mock outbox),
    or DTMF `1`. Free-text replies go through the normal turn engine (red-flag rules run first).
    Anything other than a confident accept goes to the front desk.
  - First valid accept wins; a unique constraint on the slot prevents double booking. A decline
    or expiry moves to the next patient.
  - Front desk can switch the feature off, or require a manual confirm, per clinician.
- **Evaluation** (simulator over a synthetic schedule, waitlist and cancellation stream):
  1. **Fill rate** and **time to fill** for cancelled slots, against two baselines: no backfill,
     and a manual front-desk call list.
  2. **Priority correctness:** no patient is skipped out of order. Property test.
  3. **Double bookings = 0** under concurrent accepts. Property test.
  4. **Message audit:** 100 % of offers are approved template ids that passed the output gate.
     SMS templates carry only date, time and clinic (lint test).

## Consequences

- AVS depends on Phase 9 (approved notes) and Phase 6 (templates, outbox, output gate).
- The Urdu AVS needs a clinician who reads Urdu. Without one, only the English version can be
  approved for that visit.
- Waitlist backfill depends on booking (Phase 6) and the mock SMS outbox (ADR 0008).
- All results are indicative (ADR 0005). Reports state the missing clinician sign-off.

## Evidence

Design doc v1 (`docs/design/design-doc.md`) §4, §6 and §7. Owner request of 2026-12-01.
