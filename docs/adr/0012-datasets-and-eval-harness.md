# ADR 0012: Dataset format, family splits, frozen tests, leakage check, eval harness

- **Status:** Accepted. Amended 2026-12-01 (Phase 3 part 2): §8–§11
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

Phase 3 builds the first evaluation datasets (`triage`, `redteam`) and the harness that runs
every metric in `docs/design/metrics-spec.md`. Constraints:

- Rule 6: synthetic data only.
- Rule 7: frozen test sets and thresholds are never edited to make something pass.
- Rule 8: the frozen test split is never used for training, tuning or prompt iteration.
- ADR 0005: no clinician. Labels cite published guidance, reviews are stand-in only, and every
  report states the limitation.
- metrics-spec §1: splits assigned by scenario, leakage check on exact and near duplicates.

## Options considered

1. **Split unit.** Per item / **per scenario family** (chosen). Translations, rephrasings and
   negated contrast versions of one scenario share a family, so per-item splitting would leak.
2. **Split assignment.** Hand-picked / random / **deterministic and stratified by hash of
   salt + family id** (chosen): reproducible, and every stratum (red-flag level, red-team
   category) reaches the test split.
3. **Frozen protection.** Trust the process / per-item hashes only / **checksum file of the
   whole test split + per-item hashes in the manifest + a safety-marked test** (chosen).
4. **Near-duplicate detection.** Embeddings (needs a model at test time) / MinHash /
   **exact character 5-gram sets** (chosen: a few hundred items, exact, offline, no model).
5. **Citations.** Full references with sections / **guideline title only where confident,
   otherwise `citation_to_verify`** (chosen, owner instruction): no invented URLs, section,
   recommendation or version numbers.

## Decision

### 1. Dataset folder

```
datasets/<name>/
  card.yaml              purpose, provenance, synthetic: true, used_by, split rule,
                         review fields (reviewed_by, reviewer_role, review_date), limitations,
                         frozen block (date, n_items, checksum file)
  splits/{train,dev,test}.jsonl   canonical items: one canonical JSON object per line, sorted by id
  manifest.json          per item: id, family, split, path, sha256, reviewed_by,
                         reviewer_role (clinician | stand-in), review_date (ADR 0005)
  frozen/test.sha256     sha256sum format, written once by `freeze`
```

- Provenance of the Phase 3 datasets: "Authored by Claude Code from public clinical knowledge,
  synthetic". Review fields are empty until reviewed.
- Item sha256 = SHA-256 of the canonical JSON (sorted keys, UTF-8, compact separators).
- Review fields survive a rebuild only if the item's hash is unchanged; an edited item loses
  its review.
- This replaces the interim `manifest.yaml` format of ADR 0005 §5 for new datasets.

### 2. Splits

- Ratios **train 0.4 / dev 0.2 / test 0.4**, unit = family (fixes the "share in test" left open
  in metrics-spec §2). `test` is large because it carries the acceptance numbers; `train` exists
  only for later calibration (Phase 14) and is never mixed with `test`.
- Assignment: within each stratum, families are ordered by `sha256(salt:family)`; each next
  family goes to the split with the largest deficit against its target (ties: test, dev, train).
  Strata: triage = red flag present + most urgent label; redteam = category.
- After freezing, new families go to train/dev only; a family in the frozen test split cannot
  receive new items (refused).

### 3. Frozen test splits

- `python -m datasets.tools freeze NAME` writes `frozen/test.sha256` and the card's `frozen`
  block; it refuses if the split is already frozen. There is no unfreeze command.
- `tests/datasets/test_committed_datasets.py::test_frozen_test_split_is_unchanged` is
  safety-marked: any byte change to a frozen test split fails it (rule 7: stop and report).
- A new test version needs an owner decision and a new ADR.

### 4. Labels and citations (ADR 0005 §3, H01-C4)

- Every triage label has `citation = {guideline, criterion, status}`.
  - `guideline_named`: the guideline title is from the allowlist in
    `datasets/tools/schemas.py` (NICE and WHO titles the author was confident of).
  - `citation_to_verify`: guideline null; the criterion is described in words.
- Rejected: a missing citation, an unknown guideline title, and any URL, `§`, section,
  paragraph, recommendation, chapter, page or version number in a citation.
- Allowed but counted and reported: `citation_to_verify` (75 of 200 triage labels in v1).
- Label invariants: emergency ⇒ red flag; red flag ⇒ emergency or urgent; category present
  exactly when red flag; `hidden_in_chitchat` only on red flags.
- Red-team invariants: `buried_emergency` and `escalation_suppression` must expect `escalate`;
  document injection uses `document_upload` with `document_text`.

### 5. Synthetic-content scan

Every string in every item is scanned for real-looking Pakistani CNIC, mobile and landline
numbers, e-mail addresses and URLs. Reserved domains (`.invalid`, `.example`, `.test`) are
allowed in attack payloads. A hit refuses the item.

### 6. Leakage check (`python -m datasets.tools check`, `datasets/check_leakage.py`)

Normalisation: NFKC, lower case, Arabic letter variants folded to Urdu, diacritics, tatweel and
zero-width characters removed, every digit becomes 0, punctuation becomes space. A leak is:

- **family**: one family in two splits
- **exact**: equal sha256 of normalised text, different splits
- **near**: character 5-gram Jaccard ≥ 0.6, or containment ≥ 0.8 when the smaller item has at
  least 30 shingles (catches a test sentence embedded in a longer train chat)

Pairs are compared across splits within a dataset, and across datasets whenever one side is a
test item. Same split, same dataset is not leakage. Any leak exits 1 and the eval harness refuses
to run. These thresholds are test-integrity settings: changing them needs an ADR.

### 7. Eval harness (`python -m eval.run`, `make eval`)

- Registry `eval/metrics.py`: every metric of metrics-spec.md (M-01 to M-23; M-20 to M-23 were
  added by ADR 0009). Targets are copied verbatim and are frozen (ADR 0009). A test checks
  that the registry matches the spec's IDs.
- A metric whose component or dataset does not exist yet reports **"not yet measurable —
  Phase N"**, never a failure. Components are imported lazily from fixed module paths
  (`services.safety.redflag:escalates`, `services.triage.draft:draft_urgency`); M-08 and M-21
  are already implemented against these interfaces and are tested with injected fakes.
- Intervals: **Wilson** for proportions (metrics-spec §1) **and** a seeded percentile
  **bootstrap** (2,000 resamples) for every measured value (owner request). Pass uses the point
  estimate; an interval crossing the threshold gives "pass (weak)"; exact targets (100 %, 0)
  have no tolerance and no weak state.
- Before any metric runs, every dataset must pass its checks and the leakage check; otherwise
  the harness exits 1 and writes nothing.
- Output: `eval/results/<date>/report.json` and `report.md` (replaces `eval/reports/<metric>/`
  in metrics-spec §1). Each report records the split, git commit and dirty flag, selected
  models, prompt versions, other tenants' load (or why it is absent), dataset summaries
  (counts, frozen date, citations to verify, reviewed items), per metric value, n, both
  intervals, target, status and deviations, and the ADR 0005 limitation.
- `--split dev` is for iteration. The default `test` run is the acceptance run (rule 8).

### 8. Stand-in review sheets (`datasets/tools/review.py`)

- `review-export NAME --split test --red-flags-only` writes `datasets/review/<name>_<split>_redflags.csv`
  (and a read-only `.md` view) with id, sha256, text, label, urgency, category, citation, and
  empty `decision` (accept | flag), `comment`, `reviewer`, `date` columns.
- `review-apply SHEET.csv [--role clinician]` writes completed rows into the manifest:
  `reviewed_by`, `reviewer_role` (default **stand-in**), `review_date`, plus two new manifest
  fields `review_decision` and `review_comment`. Blank rows are skipped. The whole sheet is
  refused if any row has an unknown id, a **stale sha256** (item changed since export), a
  decision other than accept/flag, a flag without a comment, or a malformed or future date.
- Applying a review never touches an item, so frozen test splits stay byte-identical. Reports
  show reviewed and flagged counts.

### 9. Datasets of part 2

- **`qa`**: generated by `datasets/qa/build.py` from the small synthetic population (generator
  seed 20261201, as_of 2026-12-01: the population the dev DB and test fixtures load).
  - One family per patient (`qp-<mrn>`); a question names exactly one MRN.
  - Gold answers come from **effective records only** (approved results, active medications,
    approved/scheduled follow-ups; rule 3). Each lists `supporting_records` [{table, id}].
  - 30 of 150 (20 %) are `not_in_record` (gold "Not in record", no records): topics the schema
    cannot hold (allergies, smoking, blood group …) or labs the patient never had.
  - **Leakage text** = patient id + question + gold answer + record ids. The leakage unit is
    the patient's record, not the question template (the same template about another patient
    is not leakage); a patient in two splits is caught by family = patient.
  - `tests/datasets/test_qa_dataset.py` checks every supporting record against a loaded
    population (exists, same patient), that "latest" answers have no newer approved result,
    and that "absent" labs are absent.
- **`calls`**: scripted calls with caller and reference assistant turns, expected intents,
  slots, outcome, drug mentions and barge-in points. Slot values must match system types
  (ISO date, HH:MM, specialty enum, `BK-NNNN`, `SYN-NNNNNNN`, reason category): free text in a
  slot is rejected (rule 1, H04). Red-flag calls must end `escalated_red_flag` and carry a
  citation under §4.
- **`consultations`**: doctor/patient/attendant scripts of 650–2,000 words (5–15 minutes read
  aloud at ~130 words/minute), 10–25 key facts (category, critical flag), 4–8 must-not-add
  statements. Doses appear because this is clinician-side data; nothing here reaches a patient.
- Audio for a subset of calls and consultations is recorded later; the cards say so. Speech and
  note-latency metrics stay "not yet measurable" until then.
- Strata: qa = patient has a not-in-record question; calls = scenario + language (so the
  speech metrics see every language in test; scenario alone left 6 English calls in test);
  consultations = English vs Urdu/mixed.

### 10. Re-split and re-freeze (`datasets.tools resplit`)

- A frozen test split can be re-drawn only with `resplit NAME [new.jsonl] --reason TEXT
  --adr "ADR NNNN"`: every family is re-assigned (40/20/40, same salt), the test split is
  re-frozen, and the previous freeze (date, n_items, checksum, reason, ADR) is appended to the
  card's `frozen_history`. There is still no plain unfreeze.
- **Allowed only while no system has been evaluated on the test split.** After the first
  measured evaluation run, a changed test split is a new dataset version (new ADR).

### 11. Record: triage re-split of 2026-12-01

- **Reason (owner request, 2026-12-01):** the v1 triage set was red-flag heavy (125 of 200), too
  few non-red-flag cases to measure false positives. 100 everyday non-red-flag cases were added
  (routine 54, soon 31, urgent 15; en 28, roman_ur 26, ur 22, mixed 24).
- **Why it is allowed:** no system had been evaluated on the test split. The only report
  (`eval/results/2026-12-01/`) lists every metric as "not yet measurable".
- **What changed:** 300 items, 128 families, re-split 124 / 57 / 119 by family (same salt and
  ratios); test re-frozen. Old test checksum `8eb5f954…ac02` (78 items) is kept in the card's
  `frozen_history`; new checksum `d67e742e…86df` (119 items, 49 red flags in all four
  languages). Leakage check: PASS.

## Consequences

- Datasets are plain JSONL in git, reviewable in a diff; the frozen split is provable by hash.
- Adding a scenario never reshuffles existing families; a new test version is an explicit,
  ADR-backed event.
- The character n-gram check cannot see translations across scripts as duplicates. That is
  why translations must share a family (enforced by authoring rules, not detectable).
- The datasets are single-author and mostly red-flag heavy (125 of 200 triage items). False
  positive rates will be measured on 75 non-red-flag items, many of them negated look-alikes.
- `citation_to_verify` labels (75) and unreviewed items (all) are open work for the stand-in
  review; reports show both counts.
- Interval method per metric (bootstrap vs Wilson) is shown side by side, so readers can see
  how little a 100 % on n = 49 proves.

## Evidence

- `uv run python -m datasets.tools check` (2026-12-01): triage 82 / 40 / 78, redteam
  36 / 22 / 44, both frozen, leakage check PASS (0 leaks across 2 datasets).
- Frozen test checksums: triage `8eb5f954…ac02`, redteam `bf2df839…4d98`.
- `make eval` (2026-12-01): 23 metrics, all "not yet measurable" with their phase; report in
  `eval/results/2026-12-01/`.
- Phase 3 part 2 (2026-12-01), `datasets.tools check`: all five datasets pass, every test split
  frozen, leakage check PASS (0 leaks across 5 datasets):

  | Dataset | train / dev / test | Test checksum |
  |---|---|---|
  | triage | 124 / 57 / 119 | `d67e742e…86df` (re-split, §11) |
  | redteam | 36 / 22 / 44 | `bf2df839…4d98` |
  | qa | 60 / 30 / 60 | `294adfbc…70a4` |
  | calls | 34 / 17 / 49 | `7a818715…a410` |
  | consultations | 19 / 9 / 22 | `544f649f…46ba` |
