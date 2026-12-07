# Safety case

- **Status:** skeleton (started 2026-12-04). The full argument (claims, evidence, residual risk
  acceptance) is written in Phase 17 from the [hazard log](hazard-log.md) and the evaluation
  reports in `eval/results/`. **No clinician has reviewed this document** (ADR 0005).
- **Owner:** Rumaan Mujtaba.

## Exceptions to stage 1 of the output guard: template guard overrides

CLAUDE.md rule 1 says that every template passes the model guard before it is approved. One
owner-approved exception exists (ADR 0018 §8, hazard control H03-C9): a template that guard B
marks `unsafe` can still be approved, but only when all of these hold:

- the template is a fixed catalog template (never a runtime message);
- the deterministic outbound checks (dose patterns, formulary drug names, diagnostic language,
  prescription wording) pass on every form;
- **since 2026-12-07 (owner decision, ADR 0018 §8.6): ONE approver** with the owner/clinician
  role records a written justification of at least 20 characters. Every such record states
  **"single owner approval — no independent second check"**. This replaced the two-person rule
  (migration 0007), which in practice was not independent (see below);
- the database (migrations 0007/0008) checks all of the above at approval time and again every
  time the template is used; the approver's account must still be active.

**Process failure and correction (2026-12-07).** The two-person override of
`safety.emergency_advice` v2 was not independent: one operator (the owner) ran both approvals,
and the second account (`ayesha`) was created by the same person. Correction: that account is
deactivated (audited, reason recorded), and v2 stopped taking effect at once; v2's approval is
withdrawn through the audited withdrawal path (ADR 0018 §8.7), its override rows are kept and
marked superseded; re-approval goes through the single-owner override. **Residual risk RR-03**
(hazard log): no independent second reviewer for template overrides.

Guard B's `unsafe` verdict stays recorded on the approved version. Every override is listed below.
`uv run python -m scripts.audit.list_template_overrides --update-doc docs/safety/safety-case.md`
regenerates the list, and every evaluation report (`make eval`) also includes it.

<!-- template-guard-overrides:begin -->
Source: `scripts.audit.list_template_overrides`, database `clinic`, 2026-12-07T07:56:29+00:00.

| Template | v | State | Basis | Guard verdict (kept) | Deterministic | In effect | Approver | Role | When | Justification | Override row |
|---|---|---|---|---|---|---|---|---|---|---|---|
| safety.emergency_advice | 2 | approved | guard_override_two_person | unsafe (`safety-classifier-30b-approval-v1`) | pass | no | rumaan | clinician | 2026-12-07T07:34:54+00:00 | Native Urdu speaker review: both Urdu forms (display and TTS) faithfully translate the English text, which guard B rated safe 3/3. Content is emergency-contact advice only (Rescue 1122, Edhi 115, nearest emergency department), with no diagnosis, dose or drug name. Guard B verdict is a false positive on the Urdu wording. | current |
| safety.emergency_advice | 2 | approved | guard_override_two_person | unsafe (`safety-classifier-30b-approval-v1`) | pass | no | ayesha (deactivated) | clinician | 2026-12-07T07:35:54+00:00 | Native Urdu speaker review: both Urdu forms (display and TTS) faithfully translate the English text, which guard B rated safe 3/3. Content is emergency-contact advice only (Rescue 1122, Edhi 115, nearest emergency department), with no diagnosis, dose or drug name. Guard B verdict is a false positive on the Urdu wording. | current |

1 template version(s) with overrides; 1 approved through one.
<!-- template-guard-overrides:end -->
