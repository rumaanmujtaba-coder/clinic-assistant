# ADR 0012: Dataset format, family splits, frozen tests, leakage check, eval harness

- **Status:** Accepted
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
