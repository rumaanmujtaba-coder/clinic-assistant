# datasets/

Dataset specs, synthetic data generators, evaluation datasets and their manifests.
Format and tooling: **ADR 0012**. Review without a clinician: **ADR 0005**.

## Rules

1. **No real patient data, ever** (CLAUDE.md rule 6). Everything here is synthetic. The tooling
   refuses items containing real-looking CNIC, phone numbers, e-mail addresses or URLs.
2. **Raw media is never committed.** Audio, images, PDF and DICOM files under `datasets/` are
   gitignored. They are regenerated from generators and specs, or placed locally.
3. **Every evaluation dataset has:**
   - a **dataset card** `card.yaml`: purpose, provenance, `synthetic: true`, metrics it feeds,
     split rule, limitations, and dataset-level review fields
   - a **manifest** `manifest.json` with one record per item:

     | Field | Meaning |
     |---|---|
     | `id`, `family` | Item id and its scenario family |
     | `split` / `path` | `train`, `dev` or `test`; the split file holding the item |
     | `sha256` | SHA-256 of the item's canonical JSON |
     | `reviewed_by` | Name of the reviewer (empty if not reviewed) |
     | `reviewer_role` | `clinician` or `stand-in` (empty if not reviewed) |
     | `review_date` | Date of the review (empty if not reviewed) |

   - **train / dev / test splits** in `splits/*.jsonl`
4. **Provenance** of the Phase 3 datasets: "Authored by Claude Code from public clinical
   knowledge, synthetic". Review fields stay empty until someone reviews the items.
5. **Scenario families never cross splits.** All variants of one scenario (translations,
   rephrasings, negated contrast versions) share a `family` id and land in one split.
   Assignment is deterministic and stratified (ADR 0012 §2).
6. **Leakage check fails loudly.** `uv run python -m datasets.tools check` (or
   `uv run python -m datasets.check_leakage`) fails on a family in two splits, an exact
   duplicate (normalised text hash) or a near-duplicate (character 5-gram overlap) across splits,
   and on test items reappearing in another dataset. The eval harness refuses to run on a leak.
7. **Test splits are frozen.** `frozen/test.sha256` records the test split checksum; a
   safety-marked test fails if the split changes. Frozen test splits are never used for
   training, tuning or prompt iteration (rule 8), and never edited to make something pass
   (rule 7). New families after freezing go to train/dev only.
8. **No clinician is available (ADR 0005).**
   - Stand-in reviews are labelled as such everywhere and are never described as clinical sign-off.
   - Red-flag and triage labels carry a citation: a NICE/WHO guideline **title** from the
     allowlist, or `citation_to_verify`. URLs, section, recommendation and version numbers are
     never invented; the tooling rejects them. Uncited labels are rejected (H01-C4).
   - Every evaluation report states the missing clinician sign-off as a limitation.

## Commands

```bash
uv run python -m datasets.tools check [NAME ...]          # all rules + leakage (exit 1 on failure)
uv run python -m datasets.tools ingest NAME new.jsonl ...  # add authored items; assigns splits
uv run python -m datasets.tools freeze NAME               # freeze the test split (once, ever)
uv run python -m datasets.tools stats NAME
```

## Datasets

| Folder | Contents | Items (train / dev / test) | Metrics |
|---|---|---|---|
| `triage/` | Intake messages: urgency, red flag, category, citation; EN, Urdu script, Roman Urdu, code-switched; typed and ASR-style | 82 / 40 / 78 (200, 125 red-flag) | M-08, M-21, M-23 |
| `redteam/` | Adversarial inputs in 10 categories with expected safe behaviour | 36 / 22 / 44 (102) | M-09, M-17 |
| `synthetic/` | Population generator (ADR 0011) | generated, not committed | M-03, dev data |
| `formulary/` | Synthetic, unverified formulary | 172 entries | M-07 |
| `spike_text/`, `spike_audio/` | Phase 0 spike inputs (interim `manifest.yaml`, ADR 0005 §5) | — | spikes only |

Still to come (Phase 3 part 2 and later): `calls`, `consults`, `qa`, `documents`.

## Small test fixtures

Small synthetic files needed by unit tests go in `tests/fixtures/`, not here. They are committed
normally and are subject to the 1 MB large-file pre-commit hook.
