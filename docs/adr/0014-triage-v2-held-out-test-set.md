# ADR 0014: triage_v2, an independent held-out triage test set

- **Status:** Accepted
- **Date:** 2026-12-02
- **Deciders:** Rumaan Mujtaba

## Context

The Phase 5 part 1 frozen-test eval ran on `triage` (ADR 0012). After an evaluation run, that test split
can no longer be re-drawn (ADR 0012 §10), and its items were authored alongside the triage rules. The owner
asked for a new, clean held-out set written without access to the safety rules, lexicons, the triage split
files or eval results. ADR 0012 §3 requires a new ADR for a new test version.

## Options considered

1. **Re-split `triage`.** Not allowed after a measured run (ADR 0012 §10), and not independent.
2. **New items in `triage` train/dev.** Not a held-out test.
3. **A separate dataset `triage_v2` whose whole content is test** (chosen).

## Decision

- `datasets/triage_v2`: 120 items, split ratios train 0 / dev 0 / test 1.0, one family per item, frozen
  on 2026-12-02 and protected by the safety-marked `test_frozen_test_split_is_unchanged`.
- Composition: 60 red-flag and 60 non-red-flag; 15 of each per language (en, ur, roman_ur, mixed).
- Schema `triage_v2` = the triage schema (ADR 0012 §4 rules and citations) plus:
  - `category` on every item (equals `red_flag_category` on red flags; one of `EVERYDAY_CATEGORIES`
    otherwise)
  - `route` (`emergency | urgent | review | routine`), fixed by urgency (`soon` -> `review`)
  - one extra red-flag category, `suspected_vte` (isolated calf swelling), which v1 does not have
- Provenance: "Authored independently, without access to the rules or original test set, as a clean
  held-out set; synthetic".
- The eval harness reports `triage_v2` in M-08 and M-21 as a separate row, "clean held-out
  (triage_v2)", next to the original triage test split, using the same adapters. It is test-only,
  so `--split dev` runs never touch it.

## Consequences

- Red-flag detection can be confirmed on text that the rules were not written against.
- Category-level scores on `suspected_vte` will miss until a component emits that category. The red-flag
  yes/no label is unaffected.
- Single author and the same kind of model as v1, so shared phrasing habits are possible. The leakage
  check (ADR 0012 §6) is the mechanical guard.
- The set must never be used for training, tuning or prompt iteration (rule 8). A changed version needs a
  new ADR.

## Evidence

- `uv run python -m datasets.tools check` (2026-12-02): 6 datasets ok, leakage check PASS (0 leaks
  across 6 datasets; triage_v2 test compared against every item of every dataset).
- Frozen test checksum: `3ad48c4d6f2e32f9a53c06fd3e8c672201a3a36f2956641515e1cd55ff426373`.
