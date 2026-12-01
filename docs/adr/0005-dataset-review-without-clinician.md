# ADR 0005: Dataset review without an available clinician

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

The dataset rules (`datasets/README.md`) required a `signed_off yes/no` field in every dataset
manifest, which assumed a clinician would sign off items. **No real clinician is available to this
project.** Some labels are safety-relevant: red flags, triage urgency, and whether a reply counts
as clinical advice. A plain yes/no field would hide who reviewed them and with what authority, and
the evaluation numbers could then look more trustworthy than they are.

## Options considered

1. **Keep `signed_off` and let the team mark items "yes".** Rejected: it implies clinical sign-off
   that didn't happen.
2. **Block all safety-relevant evaluation until a clinician is found.** Rejected for now: it would
   stall Phases 3 to 17. It remains the goal before any real deployment.
3. **Record who reviewed each item and in what role, ground safety labels in published guidance,
   and state the gap in every report** (chosen).

## Decision

1. **Manifest fields.** Every dataset manifest records these fields for each item:
   - relative path
   - sha256
   - split
   - `reviewed_by`: name, or empty if not reviewed
   - `reviewer_role`: `clinician` or `stand-in` (empty if not reviewed)
   - `review_date`

   These replace `signed_off`.
2. **Stand-in reviews are labelled as such everywhere**: in manifests, eval results, reports,
   dashboards and demo material. A stand-in review is never described as clinical sign-off.
3. **Red-flag and triage labels must cite published clinical guidance**, such as WHO or NICE
   red-flag and referral criteria. Each label records the guideline, its section or criterion, and
   its version or date. A label with no citation is invalid, and the eval harness must reject it
   (Phase 3).
4. **Every evaluation report states the limitation.** It must say that labels were not signed off
   by a clinician (stand-in review only), and say which results depend on those labels.
5. **Interim manifest format.** Until the Phase 3 dataset tooling exists, a dataset folder carries
   `manifest.yaml`. It holds dataset-level metadata (purpose, split, speakers or sources,
   limitations) plus one record per file with the fields above.

## Consequences

- Safety metrics (red-flag recall, guard detection) are **indicative, not validated**. The project
  must not claim clinical validation.
- If a clinician becomes available later, they can re-review items. Their reviews are added with
  `reviewer_role: clinician`, and the reports separate the two kinds of review.
- The extra effort is a citation per safety label. In return, every red-flag rule and label can be
  traced to a published source.

## Evidence

- Owner decision of 2026-12-01: no clinician available.
- `datasets/README.md` (updated) and `datasets/spike_audio/manifest.yaml`, the first manifest using
  these fields.
