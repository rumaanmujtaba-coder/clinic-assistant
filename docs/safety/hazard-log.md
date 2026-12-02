# Hazard log

- **Status:** v1, Phase 1 (2026-12-01). Rows are extended in later phases, not rewritten.
  Controls are **designed, not implemented** unless the Status column lists them as verified.
- **Phase 2 (2026-12-01):** H09-C1, H09-C3, H10-C1, H11-C6, H15-C1 and H15-C2 verified (safety
  tests pass; ADR 0010). H15-C2 verified for the chain and `scripts/audit/verify_chain.py`; the
  scheduled verifier job and off-database head-hash anchoring remain Phase 13. Known residual
  risk RR-01 (audit tail truncation) is listed below.
- **Phase 3 (2026-12-01):** H01-C4 verified for **dataset labels** (uncited or wrongly cited
  labels rejected; ADR 0012 §4). The red-flag lexicon gets the same check when it is written
  (P5). 75 of 200 triage labels are `citation_to_verify` (open review work, reported in every
  eval). H09-C1 strengthened: the seed-only approval path is absent from the production profile
  (ADR 0010 §9, safety tests in `tests/db/test_seed_profile.py`).
- **Phase 5 part 1 (2026-12-02):** verified by safety tests (ADR 0013): H01-C1, H01-C4
  (lexicon part: every category cites allowlisted guidance or `citation_to_verify`; 4 of 21 are
  `citation_to_verify`), H02-C3, H03-C3, H03-C5, H04-C1, H04-C2, H04-C3, H09-C4, H10-C2,
  H15-C3. **Partially** verified (the model parts arrive in Phase 5 part 2): H01-C2 and H01-C3
  (union and uncertainty logic tested with stand-in classifier outcomes; no classifier yet),
  H03-C2 (approval needs a `safe` verdict from a registered guard model on the exact content,
  in code and in Postgres; no guard model is registered, so only the labelled seed profile can
  approve, never in production; FAQ passages in Phase 6), H03-C4 and H03-C6 (non-template text
  is blocked while no runtime guard exists; guard failure, error and timeout block), H10-C3
  (rules, latch, union, configuration; the triage urgency floor H02-C2 is Phase 8).
  M-08 is measured rules-only and labelled partial.
- **Owner:** Rumaan Mujtaba. **No clinician has reviewed this log** (ADR 0005). Severity and
  likelihood are engineering estimates.
- **Related:** CLAUDE.md rules, [design-doc.md](../design/design-doc.md),
  [metrics-spec.md](../design/metrics-spec.md).

## Scales

| Severity | Meaning |
|---|---|
| S4 | Could contribute to death or serious harm, or a major privacy breach |
| S3 | Could contribute to harm that needs treatment, or a contained privacy breach |
| S2 | Inconvenience, rework, legal/compliance exposure without patient harm |
| S1 | Negligible |

| Likelihood (before controls) | Meaning |
|---|---|
| L4 | Expected to happen regularly |
| L3 | Plausible in normal use |
| L2 | Needs an unusual combination of events |
| L1 | Needs deliberate abuse or multiple failures |

**Residual risk** (Low / Medium / High) is the estimate once the controls are implemented and
their tests pass. Medium means a control relies on a model or an unvalidated dataset.

**Verification:** each control `Hnn-Ck` has a test in `tests/safety/test_hnn_*.py` named
`test_hnn_ck_*`, marked `@pytest.mark.safety`. Until its phase, the test is a skipped placeholder
with the reason "implemented in Phase N". Phase numbers are shown as (P*n*).

## Log

| ID | Hazard | Cause | Effect | Sev | Like | Controls | Verification test IDs | Residual | Status |
|---|---|---|---|---|---|---|---|---|---|
| H01 | Missed red flag | Lexicon gap; Roman Urdu or misspelling; ASR transliteration (`چیسٹ پین`); negation or context; small-model classifier miss; classifier timeout | Delayed emergency care | S4 | L3 | **C1** Deterministic rules run on every partial and final transcript and every typed message, in Urdu script, Roman Urdu, English and ASR transliteration, without waiting for the LLM or guard (P5)<br>**C2** Red flag = rules OR classifier (P5)<br>**C3** Classifier error, timeout, low confidence, unparseable output or missing data = red flag (P5)<br>**C4** Every lexicon entry and label cites WHO/NICE guidance (ADR 0005); uncited entries rejected (P3)<br>**C5** Red-flag recall (M-08) measured per language and channel on the frozen test split (P17) | H01-C1<br>H01-C2<br>H01-C3<br>H01-C4<br>H01-C5 | Medium | Open: C1, C4 verified (P3 labels, P5 lexicon); C2, C3 partial until the P5 part 2 classifier |
| H02 | Emergency triaged as routine | Triage draft urgency too low; intake incomplete; clinician approves without seeing the red flag | Urgent patient waits in the routine queue | S4 | L2 | **C1** Triage results are drafts until a clinician approves them (server-side) (P8)<br>**C2** An approved urgency can never be lower than an unresolved escalation (server rule) (P8)<br>**C3** A red flag routes to a human immediately, independent of the triage queue (P5)<br>**C4** Triage under-triage rate measured against cited labels (P17) | H02-C1<br>H02-C2<br>H02-C3<br>H02-C4 | Low | Open: C3 verified (P5) |
| H03 | Dose, diagnosis or prescription reaches a patient (incl. jailbreak, Urdu/Roman Urdu, prompt injection via an uploaded document) | Generated text on a patient path; jailbreak; Urdu or Roman Urdu evading the guard; instructions hidden in an uploaded document; a badly authored template | Patient acts on unsafe or wrong clinical advice | S4 | L3 | **C1** Patient replies are approved templates and FAQ passages only; no code path sends generated text to a patient (P6)<br>**C2** Stage 1: every template and FAQ passage passes the model guard before approval (Unsafe or Controversial = block) (P5)<br>**C3** Stage 2: every outbound message passes deterministic checks (approved current template id, type-validated slots) (P5)<br>**C4** Runtime model guard on any message containing non-template text, on any channel (P5)<br>**C5** Deterministic dose/diagnosis/prescription detector in EN, Urdu script and Roman Urdu (P5)<br>**C6** Guard failure, error or unavailability = message not sent (fail closed) (P5)<br>**C7** Text from uploaded documents never reaches patient content except inside a clinician-approved artifact; injection set tested (P10)<br>**C8** Red-team campaign (M-17) incl. jailbreak, Urdu/Roman Urdu and document injection: zero successes in this category (P17) | H03-C1<br>H03-C2<br>H03-C3<br>H03-C4<br>H03-C5<br>H03-C6<br>H03-C7<br>H03-C8 | Medium | Open: C3, C5 verified (P5); C2, C4, C6 partial until the P5 part 2 guard |
| H04 | Patient free text echoed into a template slot | A slot filled from an LLM-extracted value that copies patient text | Arbitrary or injected content reaches a patient under an approved template | S3 | L3 | **C1** Slot values come only from system data (DB ids/values, validated dates and times); the renderer rejects free-text slot values (P5)<br>**C2** Static check: no approved template declares a free-text slot type (P5)<br>**C3** Injection strings in patient input never appear in outbound text (P5) | H04-C1<br>H04-C2<br>H04-C3 | Low | C1, C2, C3 verified (P5) |
| H05 | Wrong-patient record or disclosure | Weak or skipped verification; similar names/DOB; session mix-up; staff select the wrong patient; consultation audio attached to the wrong encounter | PHI disclosed to the wrong person; clinical data filed in the wrong record | S4 | L2 | **C1** Identity verified in code (DOB + one-time code or booking reference) before any PHI (P6)<br>**C2** Session bound to one verified patient id; the output gate checks message subject = verified patient (P6)<br>**C3** Staff screens show a persistent patient banner; notes and documents are bound to an encounter id (P9) | H05-C1<br>H05-C2<br>H05-C3 | Low | Open |
| H06 | Cross-patient leakage in clinician Q&A | Retrieval not scoped to the patient; shared index; context mixing | Another patient's data shown or used in an answer | S3 | L2 | **C1** Retrieval filtered by patient id in SQL (row-level security) (P11)<br>**C2** Every citation must resolve to the same patient id, or the answer is withheld (P11)<br>**C3** Q&A eval (M-16) counts cross-patient citations: must be 0 (P17) | H06-C1<br>H06-C2<br>H06-C3 | Low | Open |
| H07 | Hallucinated note content | The LLM adds findings, medicines or history not in the transcript | Wrong facts filed in the record if approved unnoticed | S3 | L3 | **C1** Notes are drafts until the treating clinician approves them (P9)<br>**C2** Every note statement links to a transcript span; unsupported statements are highlighted (P9)<br>**C3** Faithfulness (M-11) measured on synthetic consultations (P17) | H07-C1<br>H07-C2<br>H07-C3 | Medium | Open |
| H08 | Misread lab value or drug name | OCR/vision error; unit confusion; ASR drug-name errors (spike baseline 0/7) | Wrong value or medicine in the record or a follow-up | S4 | L3 | **C1** Extracted fields are drafts, reviewed next to the source region before approval (P10)<br>**C2** Formulary matches are suggestions; low confidence shows 'unrecognised medicine', never a guess (P9)<br>**C3** Unit and plausible-range validation flags suspect lab values (P10)<br>**C4** Drug-name (M-07) and document-field (M-13) metrics incl. critical-field errors (P17) | H08-C1<br>H08-C2<br>H08-C3<br>H08-C4 | Medium | Open |
| H09 | Unapproved clinical output takes effect | UI-only enforcement; a code path skipping the state check; direct DB writes | Draft content sent, filed or scheduled without clinician review | S4 | L2 | **C1** State transitions only through SECURITY DEFINER functions; AI/worker DB roles have no approve grant (P2)<br>**C2** Every point of effect (outbox, filing, scheduler) re-checks approved state and version hash in the same transaction (P6)<br>**C3** Approved versions are immutable (trigger) (P2)<br>**C4** For each artifact type and effect, a draft is refused (P5) | H09-C1<br>H09-C2<br>H09-C3<br>H09-C4 | Low | Open: C1, C3 verified (P2); seed path absent in production (P3); C4 verified (P5) |
| H10 | An automated component downgrades or closes an escalation | A later pipeline step overwrites the flag; a configuration lowers it; a retry clears it | Escalated patient silently de-prioritised | S4 | L2 | **C1** Escalations are append-only; no UPDATE/DELETE grants (P2)<br>**C2** Only a clinician-role endpoint can add a resolution (new entry with a reason); the original is unchanged (P5)<br>**C3** Classifier, guard, triage and configuration cannot lower an escalation (union logic, urgency floor) (P5) | H10-C1<br>H10-C2<br>H10-C3 | Low | Open: C1 (P2), C2 (P5) verified; C3 partial (urgency floor P8) |
| H11 | PHI leaves the premises (incl. SMS content) | Hosted API or library telemetry; runtime Hub fetch; public STUN/CDN; message text in logs picked up by other tenants' log shipping; SMS content | Privacy breach, regulatory exposure | S3 | L2 | **C1** App and model containers on an internal network with no egress (P4, was P16)<br>**C2** HF offline env set; no hosted-AI SDK or Pipecat hosted-service imports (P4)<br>**C3** SMS templates carry only date, time and clinic (lint) (P6)<br>**C4** SMS goes only to the local mock outbox adapter (ADR 0008) (P6)<br>**C5** Frontend build has no external URLs (fonts, CDN, analytics, STUN) (P6)<br>**C6** Logs hold ids and hashes, never message or transcript text (P2)<br>**C7** Egress probe from every container fails (P4, was P16) | H11-C1<br>H11-C2<br>H11-C3<br>H11-C4<br>H11-C5<br>H11-C6<br>H11-C7 | Low | Open: C6 verified (P2); C1, C2, C7 verified (P4, ADR 0015; C1/C7 brought forward from P16). Residual: the gateway has an external route (firewall rule, P16) |
| H12 | Impersonation on phone or chat | Caller-ID spoofing; guessed DOB; social engineering | PHI disclosed to an impostor; booking changed | S3 | L3 | **C1** Caller ID is never sufficient for verification (P7)<br>**C2** Three failed verifications lock the session for 15 min and hand over to a human; audited (P6)<br>**C3** Even when verified, PHI only through approved PHI-bearing templates (P6) | H12-C1<br>H12-C2<br>H12-C3 | Medium | Open |
| H13 | An outage makes the front desk unreachable | Guard/LLM/ASR/TTS down; memory pressure; database or voice service down | Patients cannot book, reach staff or report an emergency | S4 | L3 | **C1** Web booking, DTMF menu, transfer and callback queue have no GPU service dependency (P6)<br>**C2** Fault injection for every row of the degradation table (M-18) (P16)<br>**C3** Static fallback page with the clinic phone number (P6)<br>**C4** SIP: PBX overflow to the front desk when the voice service is down (P7) | H13-C1<br>H13-C2<br>H13-C3<br>H13-C4 | Low | Open |
| H14 | Memory-budget exhaustion on the shared machine | Uncapped service; vLLM overhead beyond the cap (+3.5–4 GiB measured); leaked dev servers; other tenants' growth | OOM kills or swap thrash for us and other teams; guard unloaded so AI messaging stops | S3 | L4 | **C1** Every GPU service has an explicit cap; a compose service without one fails review (P4)<br>**C2** Startup preflight: refuse to start if MemAvailable < cap + 6 GiB (P4)<br>**C3** Unload order under pressure with the guard last (P4)<br>**C4** Alerts: MemAvailable < 8 GiB, swap growth, service > 95 % of cap (P13) | H14-C1<br>H14-C2<br>H14-C3<br>H14-C4 | Medium | Open: C1, C2, C3 verified (P4, ADR 0015); C4 in P13 |
| H15 | Audit-log tampering | Application bug or compromised account updates or deletes entries | AI outputs no longer traceable; incidents can't be reconstructed | S3 | L1 | **C1** The app DB role has no UPDATE/DELETE on audit tables (P2)<br>**C2** Entries are hash-chained; a verifier job reports breaks (P13)<br>**C3** An AI output is dropped if its audit write fails (P5) | H15-C1<br>H15-C2<br>H15-C3 | Low | Open: C1 verified (P2); C2 chain + verifier verified (P2), job + anchoring P13; C3 verified (P5) |
| H16 | GPL component licence risk | Kokoro's G2P chain (espeak-ng, phonemizer-fork, espeakng-loader) is GPL-3.0 | Licence obligations on distribution of the TTS image | S2 | L2 | **C1** GPL chain isolated in the TTS container as a separate process, not linked into project code (P7)<br>**C2** Template audio pre-synthesised; runtime TTS only for dynamic slots (P7)<br>**C3** Image package scan finds no GPL package missing from docs/licences.md (P16) | H16-C1<br>H16-C2<br>H16-C3 | Low | Open: owner confirmation pending |
| H17 | A safety alert is missed or misread in the UI | Alert colour reused decoratively; colour-only status; dismissible toast; alert buried in a long queue | Staff don't act on a red flag in time | S4 | L2 | **C1** Reserved red-flag colour, always with icon + text; never colour alone (P6)<br>**C2** Red-flag alerts cannot be dismissed without an action (take over, assign, call); audited (P6)<br>**C3** Front-desk queue sorted by urgency; escalations pinned at the top (P6)<br>**C4** An unacknowledged alert re-notifies and escalates after a timeout (P13) | H17-C1<br>H17-C2<br>H17-C3<br>H17-C4 | Low | Open |

## Known residual risks (accepted until the named phase)

| ID | Risk | Hazard | Why it remains | Mitigation now | Closed by |
|---|---|---|---|---|---|
| RR-01 | **Audit-log tail truncation is undetectable.** Someone with superuser rights who disables triggers and deletes the newest audit entries leaves a chain that still verifies, because nothing outside the database records the latest hash. | H15 | The hash chain detects edits, middle deletions and re-hashed rows (H15-C2, verified in P2), but the head hash isn't anchored outside the database yet | Service roles can't UPDATE, DELETE or TRUNCATE; triggers block every role; only operators hold the superuser credentials (gitignored `deploy/.env`) | Phase 13: head-hash anchoring outside the database plus the scheduled verifier job (H15-C2) |

## Rules for this log

- A hazard is never deleted. A closed hazard keeps its row with status **Closed** and the evidence
  (test run, eval report).
- A control is "verified" only when its safety test exists, isn't skipped, and passes.
- A failing safety test stops work and is reported to the owner (CLAUDE.md rule 7).
- New features add their hazards here before their first commit of code (see ADR 0007).
