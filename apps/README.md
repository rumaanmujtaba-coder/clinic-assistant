# apps/

Staff and patient frontends.

- Patient-facing apps show only approved templates and approved FAQ passages, and only after the
  output guard has passed them (CLAUDE.md rule 1).

## apps/web (ADR 0019)

One React + Vite + TypeScript app for patients and staff (ADR 0006). Role-gated areas:
`/patient/*`, `/staff/frontdesk/*`, `/staff/clinician/*`, `/staff/admin/*`, and the staff-only
component gallery `/staff/components`. Served by `clinic-gateway` at http://127.0.0.1:28000/
(static build + `/api/` → backend, strict CSP).

```bash
cd apps/web
PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci   # pinned by package-lock.json; never downloads a browser
npm run build                               # → dist/ (mounted read-only by the gateway)
npm test                                    # unit tests (Vitest, jsdom)
npm run test:a11y                           # axe + no-external-request checks (Playwright, cached Chromium)
npm run verify                              # build + red-flag colour/CSP/bundle checks + both suites
```

- Theme tokens: `src/theme/tokens.css` (ui-guidelines §2). The `--color-redflag*` tokens are
  reserved for `src/components/alerts/` (H17-C1, enforced by a safety test).
- All UI strings: `src/i18n/en.json` and `src/i18n/ur.json` (same keys; a test fails on
  hard-coded JSX text). Urdu strings need a native-speaker check.
- Fonts: Plus Jakarta Sans and Noto Nastaliq Urdu from `@fontsource` (OFL-1.1), bundled at build time.
