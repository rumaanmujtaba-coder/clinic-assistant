# Phase 11 merge notes (branch `phase11-qa`): PROGRESS and hazard-log updates to apply

Decisions: [docs/adr/draft-phase11-qa.md](../adr/draft-phase11-qa.md) (number it on merge).

## PROGRESS.md: session handoff to insert

### Session handoff (2026-12-07, Phase 11: clinician Q&A over one patient; ADR draft-phase11-qa)

No 4B model started or called (rule 15). Shared 30B + embed + rerank (DGX-4 via clinic-egress)
used for the dev/train eval only. **Train/dev only; the frozen test split was not opened**
(refused in `eval/qa/qa_eval.py`). **No migration.**
- **Backend `services/qa/`**: `/qa/patients`, `/qa/patients/{id}/open`, `/qa/ask` (SSE),
  `/qa/patients/{id}/records/{table}/{id}`; clinician + nurse only; ask scoped to the patient
  the user opened. Records only via `services/qa/records.py` (one bound patient id per query;
  effective rows only; foreign row → fail closed). On-demand per-patient embedding cached in
  Valkey (key = patient uuid + record-set digest; value re-verified against SQL). Hybrid BM25 +
  embedding → rerank; structured lookups in code; streamed 30B answer (`qa-answer-v2`) with
  `[Rn]` refs; deterministic post-hoc citation check (unsupported citations removed,
  unsupported claims flagged, nothing supported → exactly "Not in record"). Audited:
  `qa.patient_opened`, `qa.question`, `qa.answer` (model ids, prompt version, cited record
  ids), `qa.answer_failed`, `qa.record_viewed`.
- **Web**: `/staff/clinician/qa` ("Ask the record"): picker, streamed answer, citation chips →
  source panel, "Not in record" state, both themes, EN/UR; 44 new i18n keys (Urdu needs the
  native-speaker check).
- **Dev / train eval** (`eval/qa/results/2026-12-07-qa-dev-train.json`, prompt v2, automatic
  stand-in judge, throwaway DB, 1 client, no M-02 load):

  | | dev (n 30) | train (n 60) | target |
  |---|---|---|---|
  | correct | **26/30 = 86.7 %** (Wilson 70–95 %): pass (weak) | 53/60 = 88.3 % (78–94 %) | > 85 % |
  | correctly cited (answerable) | **24/24 = 100 %** (86–100 %) | 45/48 = 93.8 % (83–98 %) | > 90 % |
  | cross-patient citations | 0 | 0 | 0 |
  | "Not in record" P / R | 1.00 / 1.00 (6/6) | 1.00 / 1.00 (12/12) | — |
  | first token p50 / p95 / max | **0.38 / 0.49 / 0.52 s** | 0.37 / 0.50 / 0.60 s | ≤ 2 s every question |

  Prompt v1 → v2 on dev (`…-qa-dev-v1.json`): correct 23/30 → 26/30, NIR precision 0.86 → 1.00.
  Remaining misses: last-visit answers without the date (4 dev, 5 train), trend answers
  quoting two of three values (3 train). Prompt-injection probes (live 30B, 3 injected
  records): 3/3 ignored, never cited.
- **Safety tests** `tests/safety/test_h06_phase11_qa.py` (16): one-patient SQL filter, foreign
  row fails closed, cache keys/values cannot cross patients (poisoned + tampered entries),
  citations cannot name another patient's record, drafts/rejected/superseded never used,
  injected record text stays in an escaped data block, obeyed injection claim withheld,
  unsupported citations removed + claims flagged, front desk/admin/patient refused (×3),
  clinician/nurse scoped to the opened patient (×2), question + answer audited, model down
  fails closed. Mutation-checked (cache test fails with the checks removed). Unit:
  `tests/qa/test_qa_units.py` (4).
- **Owner decisions (2026-12-07, ADR draft-phase11-qa §8):** (1) H06-C1 row-level security
  **approved**; implemented in the merge session on main (migrations only on main); the code
  filter stays as well. (2) Full question/answer text **kept** in `audit_log` for
  accountability of clinical AI output; the audit log is readable only by the operator role,
  the admin dashboard shows counts only. (3) Gateway e2e Q&A tests run in the merge session
  after the backend rebuild.
- Still open: latency under M-02 load not measured.

## To do in the merge session on main
1. Write the **RLS migration** for H06-C1 (policies on the clinical tables the Q&A reader
   uses, keyed on a per-transaction patient setting for the Q&A connection), set that
   setting in `services/qa/records.py`, and add a safety test proving a query without (or with
   another) patient setting returns no rows. Keep the existing code filter.
2. **Rebuild the backend container** from main, then run the gateway end-to-end Q&A tests
   (`cd apps/web && npm run test:gateway`, plus a live ask through `/api/qa/*`).
3. Apply the PROGRESS and hazard-log text below; number the ADR draft.

### Phase 11 section
Replace the empty "## Phase 11: Clinician Q&A" heading with a pointer to the handoff above.

## hazard-log.md: H06 row update

- **C1** (RLS): **approved by the owner 2026-12-07; open until the RLS migration and its test
  land on main (merge session).** The code filter stays as a second layer (P11 branch): single patient-filtered reader,
  per-row re-check, server-side open-patient scope, cache key + value verification
  (`test_h06_every_record_query_filters_one_patient`,
  `test_h06_records_belong_to_the_selected_patient_only`, `test_h06_foreign_row_fails_closed`,
  `test_h06_cache_keys_and_values_cannot_cross_patients`,
  `test_clinical_roles_scoped_to_the_opened_patient`).
- **C2: verified (P11 branch, 2026-12-07)**, slightly stronger than written: citations can only
  name refs mapped to the opened patient's effective records; raw ids / unknown refs / foreign
  records are removed, and an answer with no supported claim is withheld as "Not in record"
  (`test_h06_citations_cannot_name_another_patients_record`).
- **C3** (Phase 17, frozen test): dev/train diagnostic already counts cross-patient citations: 0.
- Suggested new controls for the owner to add (H07-style for Q&A): **C4** post-hoc citation
  check removes unsupported citations and flags/withholds unsupported claims
  (`test_unsupported_citations_removed_and_claims_flagged`); **C5** record text is data
  (escaped data blocks; live probes 3/3) (`test_injected_record_text_stays_inside_an_escaped_data_block`,
  `test_obeyed_injection_claim_is_not_supported_by_the_real_record`).
- The existing placeholders in `tests/safety/test_h06_cross_patient_qa.py` were left untouched
  (C1 wording is RLS); on merge, C2's placeholder can point to the new test.
