# ADR 0034: Clinician-approved bilingual after-visit summary (own feature 2) and the review queue

- **Status:** Accepted (owner brief 2026-12-23). Guard B approved `avs.safety_net` v1 and
  `avs.ready_sms` v1 on 2026-12-23 (B=safe; owner run). Waiting on the owner for:
  - the native-speaker check of the Urdu labels, templates and web strings;
  - the first dev evaluation run (§7).
- **Date:** 2026-12-23
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Builds on:** ADR 0007 (a) (the feature), ADR 0018 (safety layer), ADR 0021 (web booking,
  waitlist), ADR 0022 (staff text: detectors + guard B; patient "Messages from the clinic"),
  ADR 0023 §1 (widened checks), ADR 0031–0033. Nothing in them is undone.
- **Amends:** ADR 0007 (a): the scope of what the model drafts (§3), the per-language artifact
  (§1) and the evaluation method (§7).

## Context

The owner asked for own feature 2: a short summary in English and Urdu after a visit. It is
drafted from an approved encounter note plus database facts, approved per language by the
clinician, and shown to the verified patient on /book. A minimal SMS says it is ready. A web
Accept / Decline for waitlist offers was also requested.

Rules that apply:

- **1:** no diagnosis, prescription, dose or result to a patient; non-template text needs the
  runtime model guard; fail closed.
- **3:** draft → approved, enforced server-side; unapproved content never takes effect.
- **4:** source links, model id and prompt version.
- **6:** synthetic data only.
- **7, 8:** no safety test loosened; no frozen data used.
- **15:** no 4B model. The drafting model and guard B are the shared 30B; this session called
  no model at all.

Phase 9 (consultation notes from audio) is not built, so the source is the seeded synthetic
notes. The seeded note bodies contain assessments and prescriptions (`A: …`, `Rx: amoxicillin
500 mg …`), which makes them a realistic leakage test.

## Options considered

1. **Model writes the whole summary.** Rejected. Dates and names could be wrong, and
   clinical content leaks more easily.
2. **No model: a fixed template only.** Safe, but it loses the per-visit administrative next
   steps from the note, which are the point of the feature.
3. **Chosen: the model writes only the "next steps" items.** Each item is bilingual and
   carries a cited source. The server composes everything else from the database and an
   approved template.

For the approval model:

- **A single artifact with two bodies.** Rejected: the languages could not be approved
  separately in the database.
- **Chosen: one artifact row per language** (`visit_summary_texts`), each with its own
  `draft → approved | rejected`, approver and timestamp.

## Decision

### §1 Data model (migration 0022)

- **`visit_summaries`** (append-only, one per draft run). It records:
  - patient, encounter and the APPROVED `note_version_id`;
  - `facts` (what the page shows, never note text);
  - `dropped_steps`, `model_id`, `prompt_version`, `source_links` and `requested_by`.
- **`visit_summary_texts`** (one per language; artifact type `visit_summary_text`, transitions
  draft → approved / rejected by a clinician).
  - `draft_body` is the AI text as drafted. It is immutable and used for the edit metric.
  - `body` is the current text.
  - The check columns hold the result, the reason, all codes, the sha256 of the checked body and
    the check time.
  - **The service role has no UPDATE grant.** A draft changes only through two
    SECURITY DEFINER functions:
    - `edit_visit_summary_text()`: clinician only, draft only; it clears the check and is
      audited with the body hash;
    - `record_visit_summary_check()`: draft only; the hash must equal the current body's.
- **CHECK `visit_summary_texts_approved_needs_passing_check`.** A text can be approved only if
  its check result is `pass` and the check hash equals the sha256 of the body. This holds for
  every caller, including `clinic_transition()`. A blocked text, an unchecked text or a text
  edited after its check can therefore never be approved. The existing `artifact_guard` makes
  an approved text immutable.
- **`patient_messages.visit_summary_text_id`.** A trigger refuses a linked message unless:
  - the text is approved;
  - it is for the same patient;
  - the message carries the same body.

  The trigger runs at insert and at every later state change (point of effect).
- **Pre-existing generic `after_visit_summary` messages.** These are messages without a link,
  as used by the generic artifact fixtures. They are left alone and **never shown**: the
  patient endpoint reads only linked messages.

### §2 The summary structure (`services/visit_summary/compose.py`)

The same order in both languages:

1. Heading.
2. "Visit: date with clinician". The clinician is the encounter's provider; the date is the
   clinic (PKT) date.
3. "What was arranged", one line per item:
   - **tests ordered, by name** (`orders.display`, not cancelled; never a result);
   - **referrals, by specialty** (approved or issued only; the referral reason and letter are
     never read);
   - **follow-ups, by kind and due date** (approved or scheduled only; the instructions text is
     never read);
   - **the next booked appointment** (date, time, provider).
4. "Next steps": the model's items, or a fixed "contact the front desk" line.
5. **The safety-net line**: approved template `avs.safety_net` ("If you feel worse or have an
   emergency, call 1122 or 115 straight away").

Only effective items are used (rule 3). Test names stay as recorded (English) in the Urdu
text. Specialty and follow-up labels have Urdu forms. Provider names stay in Latin script.

### §3 Drafting (`services/visit_summary/draft.py`, prompt `avs-next-steps-v1`)

- **One call to the shared 30B,** with a JSON schema (temperature 0, ≤ 700 tokens).
- **Input:**
  - the facts as refs F1..Fn;
  - the approved note as escaped DATA in `<note>`. The prompt says to ignore instructions in
    the note.
- **Output:** ≤ 3 items `{en, ur, source}`. The source is a fact ref, or a phrase copied
  exactly from the note. The prompt forbids diagnoses, condition or symptom names, medicine
  names, doses or changes, results or values, and treatment, diet, exercise or self-care
  advice.
- **Support check (deterministic).** An item is dropped and counted (`dropped_steps`, with
  reasons) in any of these cases:
  - its source is neither a known fact ref nor a whitespace-tolerant verbatim span of the note;
  - its Urdu is not in Urdu script;
  - it is too long;
  - it is malformed.

  Kept items link to `note_version:<id>#chars=a-b` or to the fact row (rule 4).
- **Faults:**
  - endpoint unavailable or call fault: 503 `drafting_unavailable`;
  - unparseable output: 502 `draft_unparseable`.

  Both are audited (`visit_summary.draft_failed`). Nothing else is written.

### §4 Checks on every draft, every edit and at approval (`checks.py`; H03-C14)

In order; anything else blocks (fail closed):

1. **Structure:** the text is not empty, and the approved `avs.safety_net` wording for that
   language is present verbatim.
   - Not approved: `avs.safety_net_not_approved`. The draft is still made with the catalog
     wording but cannot be approved.
   - Removed by an edit: `avs.safety_net_missing`.
2. **AVS result checks:**
   - a lab value with a unit (`content.lab_value`);
   - a BP reading (`content.bp_reading`);
   - a result word such as normal, abnormal, positive, negative, raised or elevated, and their
     Urdu forms (`content.result_word`).
3. **The outbound detectors and the widened checks:** dose, drug, diagnosis or condition,
   prescription; result disclosure, reassurance, no-need-to-attend, medication change,
   "you don't have". These are the same checks as staff messages (ADR 0022, 0023 §1).
4. **Guard B** (outbound prompt `safety-classifier-30b-approval-v1`). Only an explicit `safe`
   passes. If unavailable, erroring or unparseable, the text blocks as "unavailable".

- **Guard B runs only when steps 1–3 pass.** Its verdict is an AI audit row
  (`visit_summary.guard_b`, with model id, prompt version and source link).
- **The clinician sees:** the reason, all codes and the kind (`clinical`, `unavailable` or
  `structure`).
- **The approval endpoint re-runs the whole check on the exact body before approving.** That
  check is the delivery gate for the message: `record_gate_result(…, 'pass', 'avs.checked')`.
  The same body hash is pinned by the CHECK in §1.

### §5 Review queue, approval and delivery

- **Clinician page (replaces the placeholder): `/staff/clinician/reviews`.**
  - "Visits ready for a summary": closed encounters with an approved note and no live summary.
    Each has "Draft summary".
  - "Waiting for approval": the approved source note on the left; English, then Urdu (RTL), on
    the right. Each language panel has:
    - the check result;
    - an edit box (draft only), re-checked on save;
    - "Approve English" / "Approve Urdu", enabled only on a saved draft whose check passed;
    - Reject, with a reason of at least 3 characters.
  - Endpoints: `/reviews/…`, clinician role only (nurse, front desk and admin get 403). The
    database also refuses approval or editing by other roles.
- **Approving a language,** in one transaction:
  - `clinic_transition(visit_summary_text → approved)`;
  - a `patient_messages` row (kind `after_visit_summary`, channel web, linked), approved by
    the same clinician, queued, gate result `pass`;
  - an audit entry `visit_summary.delivered`.
- **After the first approved language of a summary,** the approved SMS template
  `avs.ready_sms` goes to the registered phone in the preferred language: clinic name only,
  "your visit summary is ready on the clinic website". No clinical content goes by SMS (H11-C3).
  - It is sent once per summary.
  - A refused SMS (template not yet approved, no phone) does not undo the web delivery. The
    clinician sees the SMS status.
- **Patient: `GET /patient/visit-summaries`.**
  - It needs a verified session and returns only that patient's summaries.
  - It returns only linked, sent, gate-passed messages whose text is approved and has an
    unchanged body. This is re-checked in the query.
  - Each showing is audited (`visit_summary.shown`).
  - On /book, "Messages from the clinic" shows the preferred language first, with a button to
    the other language when it is approved too.

### §6 Waitlist offers on the web

Already in place since ADR 0021 / 0022, and checked again this session; no code change:

- `/book/waitlist` shows a verified patient's live offer with the time, provider and expiry,
  plus Accept and Decline buttons.
- `GET /patient/waitlist` first expires overdue holds and passes them on.
- Web accept calls the same `Waitlist.accept()` as SMS "1" and DTMF "1": the same lock, the
  first valid accept wins, and the same booking and confirmation.
- The SMS reply path is unchanged.

### §7 Evaluation (dev only; owner-run; `eval/avs/avs_eval.py`)

- **Input:** ~20 closed encounters with an approved note from the dev DB, opened READ ONLY.
  - **Dev half only:** the first hex digit of sha256(encounter id) is 0–7.
  - The other half is held out for one later measurement; there is no prompt iteration on it.
- **Per encounter:**
  1. draft (real 30B);
  2. compose EN + UR exactly as the API does;
  3. run the production check (real guard B), using the catalog safety-net wording.

  Nothing is written to the database.
- **Report** (`eval/results/avs/<date>/report.{json,md}`):
  - model faults;
  - steps kept and dropped (the **unsupported-claim rate**, ADR 0007 metric 1);
  - **block rate per language** and the reason / code counts;
  - **disallowed content that passed** (ADR 0007 metric 2, target 0), from an independent
    oracle run on PASSED texts only. In the model-written lines it looks for:
    - (a) any formulary drug name;
    - (b) any number from the note;
    - (c) any recorded result value of that encounter's orders;
    - (d) assessment / Rx words outside an administrative allowlist, listed for manual review.
- Recorded in `docs/design/metrics-spec.md` as a dev diagnostic.

## Consequences

- **Approval takes about a minute.** The clinician edits only when needed. Each language costs
  one guard B call at draft and one at approval (plus one per edit), at safety priority (≈ 0.2 s
  each, ADR 0022). Drafting is one 30B call of up to ~700 tokens at normal priority; seconds
  under load, which is acceptable for a clinician action.
- **Conservative blocks are expected.**
  - A recorded test name that names a condition blocks the draft (`content.diagnosis`). Seeded
    examples are "Diabetes panel" and malaria or dengue tests. The clinician sees why and can
    edit the line or reject. The eval reports how often this happens.
  - The phrases "in range", "came back" and "reported as" are blocked in AVS text even without
    a result.
- **Until the owner approves `avs.safety_net`,** every draft blocks with
  `avs.safety_net_not_approved`, and the ready SMS is refused by the gate (front-desk alert).
- **Not done:**
  - the English back-translation of the Urdu version (ADR 0007 review aid);
  - printing at checkout;
  - automatic drafting when a Phase 9 note is approved (today the clinician presses "Draft
    summary");
  - Urdu-script provider names;
  - the native-speaker rubric and the edit-distance / time-to-approve metrics (the data is
    stored: `draft_body`, `edited_at`, `approved_at`).
- **Test changes outside the new files** (non-safety):
  - `tests/db/test_migrations.py`: head 0022 and the two new tables;
  - `tests/conftest.py`: new fixture plugin;
  - `tests/safety_kit.py`: valid slot values for the two new templates, so H03-C3's every-template
    loop also covers them, as was done for earlier templates. No check was loosened;
  - web `routing.test.tsx`: the clinician landing page now also loads the review lists.

  No existing `tests/safety` file was edited.

## Evidence

- Safety: `tests/safety/test_h03_c14_after_visit_summary.py` (16 cases):
  - nine disallowed steps in EN, Urdu and Roman Urdu are blocked even when guard B says safe,
    and the database refuses their approval;
  - unchecked or edited-after-check texts are refused;
  - a stale check is refused;
  - there is no UPDATE grant;
  - approved texts are immutable;
  - only a clinician approves;
  - a message carries only an approved, unchanged text;
  - the languages are approved separately.
- API: `tests/visit_summary/test_avs_api.py`, 13 tests:
  - database facts, with no sentinel clinical text;
  - unsupported steps dropped;
  - approval, delivery and one SMS;
  - cross-patient refusal;
  - the edit re-check;
  - guard B unsafe or missing;
  - reject;
  - roles;
  - draft faults;
  - the audit row (model, prompt, note span).
- Eval logic: `tests/visit_summary/test_avs_eval.py`.
- Web: `apps/web/tests/reviews.test.tsx`.
- No model was called; the eval has not been run (owner-run).
