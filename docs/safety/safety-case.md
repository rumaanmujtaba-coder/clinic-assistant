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
- two different clinicians each record a written justification of at least 20 characters;
- the database (migration 0007) checks all of the above at approval time and again every time the
  template is used.

Guard B's `unsafe` verdict stays recorded on the approved version. Every override is listed below.
`uv run python -m scripts.audit.list_template_overrides --update-doc docs/safety/safety-case.md`
regenerates the list, and every evaluation report (`make eval`) also includes it.

<!-- template-guard-overrides:begin -->
Source: `scripts.audit.list_template_overrides`, database `clinic`, 2026-12-04T12:30:14+00:00.

**No template guard overrides recorded.**
<!-- template-guard-overrides:end -->
