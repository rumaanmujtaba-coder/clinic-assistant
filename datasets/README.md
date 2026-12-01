# datasets/

Dataset specs, synthetic data generators, and split manifests.

## Rules

1. **No real patient data, ever** (CLAUDE.md rule 6). Everything here is synthetic.
2. **Raw media is never committed.** Audio, images, PDF and DICOM files under `datasets/` are
   gitignored. They are regenerated from generators and specs, or placed locally.
3. **Every dataset folder MUST have a committed manifest** listing every file in that dataset
   (file format to be fixed in Phase 3):

   | Column | Meaning |
   |---|---|
   | `relative path` | Path relative to the dataset folder |
   | `sha256` | SHA-256 of the file contents |
   | `split` | Which split the file belongs to (split names defined in the dataset spec) |
   | `reviewed_by` | Name of the reviewer (empty if not reviewed) |
   | `reviewer_role` | `clinician` or `stand-in` (empty if not reviewed) |
   | `review_date` | Date of the review (empty if not reviewed) |

   The manifest makes two things provable even though the files themselves are not in git:
   - **Frozen test sets are frozen.** Any change to a frozen-test file changes its hash.
   - **No leakage.** No hash may appear in more than one split.

4. **No clinician is available (ADR 0005).**
   - Stand-in reviews are labelled as such everywhere and are never described as clinical sign-off.
   - Red-flag and triage labels must cite published clinical guidance (for example WHO or NICE
     red-flag criteria): the guideline, its section or criterion, and its version or date.
   - Every evaluation report states the missing clinician sign-off as a limitation.

5. **Frozen test splits** are never used for training, tuning or prompt iteration (CLAUDE.md
   rule 8), and their manifest entries are never edited to make something pass (rule 7).

## Small test fixtures

Small synthetic files needed by unit tests go in `tests/fixtures/`, not here. They are committed
normally and are subject to the 1 MB large-file pre-commit hook.
