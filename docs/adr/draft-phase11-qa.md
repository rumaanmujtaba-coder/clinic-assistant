# ADR draft (Phase 11): Clinician Q&A over one patient's approved record

- **Status:** Draft (branch `phase11-qa`, 2026-12-07). To be numbered and merged by the owner.
- **Deciders:** Rumaan Mujtaba (pending); proposed by Claude Code.
- **Related:** design doc §2, metrics-spec M-14/M-15/M-16, hazard H06, ADR 0016/0020 (shared
  models on DGX-4), ADR 0018 (safety layer), ADR 0019 (web shell), ADR 0005 (stand-in judge).

## Context

Clinicians and nurses need answers about ONE patient's history, with every fact traceable to a
record. Hazards: cross-patient leakage (H06), drafts taking effect (rule 3), hallucinated or
unsupported facts, prompt injection through record text, untraceable AI output (rule 4). Rule
15: no 4B model. Constraint for this branch: **no database migration**.

## Decision

### §1 Access and scoping
- `/qa/*` routes require role `clinician` or `nurse` (403 for front desk, admin, patient).
- The user first **opens** one patient (`POST /qa/patients/{id}/open`); the server stores
  user → patient in Valkey (`qa:v1:open:<user>`, 4 h; in-process fallback). `POST /qa/ask` and
  the source-record route refuse any other patient id (`patient_not_open`).
- **Hard filter in code (H06-C1 substitute):** `services/qa/records.py` is the only reader of
  clinical tables for Q&A. Every query binds exactly one parameter, `patient_id = %(pid)s`; each
  row is re-checked in Python and a foreign row raises `CrossPatientRow` (fail closed). The
  hazard log's H06-C1 wording is **row-level security in SQL**: that needs a migration and is
  NOT done here (owner decision, §8).

### §2 Sources: effective records only
Approved note versions; approved results; follow-ups approved/scheduled/completed; referrals
approved/issued; encounters, vitals, medications (active and past, with status), orders and
appointments (no draft state). Drafts, rejected and superseded rows are never selected. The
`documents`/`extracted_fields` tables are empty until Phase 10 and are not read yet.

### §3 Retrieval on demand
- On open, the patient's records are rendered (one chunk per record; long text split at 700
  chars with overlap), embedded with the shared `qwen-embed`, and cached in Valkey for 30 min.
- **Cache key** `qa:v1:idx:<patient uuid>:<digest of the current effective record set>`; the
  value repeats the patient id per chunk and every chunk is checked against the records loaded
  from SQL now. Any mismatch discards the whole entry (no partial use). A newly approved
  record changes the digest, hence the key.
- Search: BM25 + cosine, reciprocal-rank fusion, top 24 → shared `qwen-rerank` → top 10.
  Embed down → keyword-only (flagged); rerank down → fused order (flagged).
- **Structured lookups in code** (no model): latest lab value, last three values with a
  direction (< 5 % change = stable; lower-is-better labs), current medicines, last BP, last
  visit, pending orders, overdue follow-ups, referrals, missed appointments. A named lab with no
  result yields an explicit absence fact.

### §4 Answering
- Shared 30B (`qwen-chat`, DGX-4 via clinic-egress), streamed, temperature 0, 320 tokens,
  prompt `qa-answer-v2`, client-side limiter priority `other`.
- Records are given as **data** inside `<record ref="Rn">` blocks with `< > &` escaped; the
  system prompt says instructions inside records are ignored. The model may cite only `Rn`
  refs, which map only to this patient's records.
- **Post-hoc citation check (deterministic):** claim = sentence/line. Facts = numbers and ISO
  dates (MRNs and refs excluded). A cited record is kept if it contains at least one of the
  claim's facts (no-number claims: ≥ half the content words); unknown refs, raw ids and
  non-supporting records are removed and counted. A claim is supported if its kept records
  contain all its facts (a bare count equal to the number of kept records is accepted). If no
  claim is supported → the answer is withheld and the reply is exactly **"Not in record"**.
  Partially unsupported answers are shown with the unsupported claims flagged.
- The stream shows a marker-stripped draft labelled "Checking citations…"; the `final` event
  replaces it with the checked answer. A stream that ends without `final` shows an error.
- Model unavailable → `llm_unavailable` error, no answer (fail closed).

### §5 Audit (rule 4)
Append-only `audit_log` rows: `qa.patient_opened`, `qa.question` (user; question text + sha256,
role), `qa.answer` (ai; model ids of chat/embed/rerank as `repo@revision`, prompt version,
`source_links` = cited record ids, or the consulted records for "Not in record"; details: user,
answer text, cited ids, removed/unsupported counts, flags, timings), `qa.answer_failed`
(service), `qa.record_viewed`. If the answer's audit write fails, the answer is not released.
Question and answer text are stored in the on-premises audit log (synthetic data only today);
the model call records keep hashes only (H11-C6).

### §6 UI
`/staff/clinician/qa` (clinician, nurse): patient picker, open-patient header with "Change
patient" (clears question, answer, source panel; late events from the old request dropped),
question box, streamed draft + checked claims with citation chips, flagged unsupported claims,
a distinct "Not in record" state, source-record side panel (focus management, Escape), AI
disclosure, EN/UR (RTL), both themes, axe checks.

### §7 Evaluation (train/dev only; `eval/qa/qa_eval.py`, test split refused in code)
Real API in-process against a throwaway database with the small population; one client,
sequential; automatic stand-in judge (ADR 0005). Prompt v1 → v2 changed on dev only (always
give dates; no computed numbers); the judge accepts the trend direction by stem
(worsening/worsened). Results: see `docs/notes/phase11-merge-notes.md`.

### §8 Owner decisions needed
1. **H06-C1 as written (RLS) needs a migration** (policies on the clinical tables keyed on a
   per-transaction patient setting for the Q&A role). This branch substitutes a code-level hard
   filter + cache checks; H06-C1 stays open until RLS is approved and added.
2. Storing question/answer **text** in `audit_log` (vs hashes only).
3. Latency was measured without the M-02 concurrent load (single client); under load the
   shared 30B's `max-num-seqs 4` queue (ADR 0020 §6) will dominate first-token time.

## Consequences
- No migration, no new service, no new dependency (httpx, redis already locked), no 4B model.
- Unsupported answers degrade to "Not in record" — safe but can hide a correct answer whose
  wording the deterministic check cannot match (e.g. paraphrased complaints).
- Valkey down → each open/ask re-embeds (slower), scope still enforced in process.
