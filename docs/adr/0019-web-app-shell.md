# ADR 0019: Web app shell (apps/web): theme, fonts, bilingual RTL, role routing, components

- **Status:** Accepted (Phase 6 part 1, built 2026-12-04)
- **Date:** 2026-12-04
- **Deciders:** Rumaan Mujtaba (Phase 6 part 1 brief, 2026-12-04)

## Context

Phase 6 needs the first frontend. ADR 0006 already fixed **one React + Vite + TypeScript app**,
served as a static build by nginx, with self-hosted fonts and no CDN. `docs/design/ui-guidelines.md`
fixes the tokens, the reserved red-flag colour (H17), RTL and the component inventory. Constraints:

- **Rule 5 / H11:** zero external requests at runtime (no CDN, Google Fonts, analytics).
- **Rule 1:** patient pages always show the AI disclosure; nothing generated reaches a patient
  (this part has no chat backend yet, so the pages are empty shells).
- **Rule 3:** the UI never decides an approval; the server enforces `draft → approved`.
- **H17-C1/C2:** reserved red-flag colour; red-flag alerts cannot be dismissed without an action.
- WCAG 2.1 AA in both themes; Urdu needs full RTL and Nastaliq.
- No AI model is used (rule 15 not triggered). No GPU.

## Options considered

1. **i18n library (i18next/react-intl) vs a small in-house provider.** The app needs two languages,
   flat keys and `{name}` placeholders. A 60-line provider plus JSON files avoids a dependency;
   plurals/ICU can be added later if needed. **Chosen: in-house.**
2. **Fonts: vendored woff2 files vs npm `@fontsource/*`.** npm packages pin the version in the
   lockfile, carry the OFL text, and Vite bundles them at build time. **Chosen: @fontsource.**
3. **Accessibility testing: axe in jsdom vs axe in a real browser.** jsdom cannot compute colour
   contrast. A Playwright Chromium is already cached on the machine (no download), so axe runs in
   real Chromium under the production CSP. **Chosen: both** (jsdom for unit tests of behaviour,
   Playwright + axe for WCAG).
4. **Theme preference per user: server-side vs browser storage keyed by user id.** The guidelines
   say staff preferences are stored server-side; that needs a schema change (migration, ADR 0010
   tables) for a cosmetic value. **Chosen for now: `localStorage` keyed by user id**, try/catch
   guarded; server-side storage deferred (§4).

## Decision

1. **App:** `apps/web`, React 19.3, React Router 8.5, Vite 8.4, TypeScript 7.0, exact versions in
   `package-lock.json` (npm, `npm ci`). Nothing from npm runs on the server.
2. **Theme** (`src/theme/tokens.css`): the ui-guidelines §2 tokens verbatim as CSS variables, light
   and dark. Default follows `prefers-color-scheme`; the toggle (System / Light / Dark) sets
   `data-theme` on `<html>`. Token blocks also apply to any element with `data-theme`, so the
   gallery can show both themes side by side. Under `prefers-reduced-motion: reduce` every
   transition and animation is 0 ms. AA contrast is checked twice: token pairs (unit test, both
   modes, including the system-dark block) and axe on rendered pages.
3. **Fonts:** Inter 5.3.0 (Latin 400/600) and Noto Nastaliq Urdu 5.3.0 (Arabic-script 400/700)
   from `@fontsource`, OFL-1.1 (confirmed from the packages' LICENSE files; `docs/licences.md`).
   Bundled as files (`assetsInlineLimit: 0`, no `data:` URIs). `--font-urdu` is
   `"Noto Nastaliq Urdu", "Inter", serif`: Latin drug names and numbers inside Urdu text fall
   through to Inter (a small refinement of the guidelines' "then serif").
4. **Preferences:** theme in `localStorage` key `clinic.theme.v1.<user id>` (`anon` before sign-in),
   language in `clinic.lang.v1`. Only preferences are stored there; the session token is in
   `sessionStorage` (cleared when the tab closes), never in `localStorage` or a URL. **Deferred:**
   server-side staff preferences (needs a column on `users` or a preferences table; proposed for
   Phase 13 admin work).
5. **Routing and roles** (`src/auth/roles.ts`): login against the existing `/auth/login` +
   `/auth/me` (ADR 0010). Areas: `patient` → patient only; `frontdesk` → front_desk;
   `clinician` → clinician **and nurse** (the backend has five roles; nurses review in the
   clinician workspace); `admin` → admin; `/staff/components` gallery → any staff role. A user
   opening another area is redirected to their own home; signed-out users go to `/login`. The
   router only decides what is shown: authorisation stays in the API and the database (ADR 0006).
6. **Components** (ui-guidelines §8): Button (primary/secondary/ghost, loading, disabled), inputs
   (text, textarea, select, date, time, one-time code, phone, search; label + text error), Card
   (default/interactive/selected), Table (sortable, sticky header, row badges, arrow-key rows),
   StatusBadge (10 kinds, icon + text), AlertBanner (info/warning/degraded), RedFlagBanner, chat
   bubbles (`dir="auto"`, `<bdi>` for times), ApprovalPanel (source ‖ draft, AI-draft badge,
   citation chips, approve only by click + confirmation dialog, reject needs a reason), AI
   disclosure bar, language and theme toggles. `/staff/components` shows every component in four
   frames (light/dark × English/Urdu), synthetic content only.
7. **Red-flag colour (H17-C1):** the `--color-redflag*` tokens and their raw values may appear only
   in `tokens.css` (definition) and `components/alerts/redflag.css`; the red-flag classes only in
   `RedFlagBanner.tsx` and `StatusBadge.tsx`. Enforced by the safety test
   `tests/safety/test_h17_alert_missed_in_ui.py::test_h17_c1_reserved_colour_icon_text`
   (with positive controls). **RedFlagBanner (H17-C2, UI part):** `role="alert"`, icon + what /
   patient / when, only three actions (Take over, Assign to clinician, Call patient), no close
   button, no auto-hide, no Escape handling; it stays until its owner removes it after the action.
   The *audited* half of H17-C2 needs the backend action endpoints (front-desk queue, Phase 6
   part 2), so the H17-C2 safety placeholder stays skipped.
8. **Delivery:** `clinic-gateway` gets a server on container port 8000, published at
   **`127.0.0.1:28000`**: static files from `apps/web/dist` (mounted read-only), SPA fallback to
   `index.html` (no-cache), hashed assets cached 30 days, and `/api/` → `clinic-backend:8000` with
   the prefix stripped (same origin, so `connect-src 'self'`). Headers on every response:
   `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src
   'self'; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action
   'self'; frame-ancestors 'none'`, plus `nosniff`, `no-referrer`, `X-Frame-Options: DENY`, COOP and
   a Permissions-Policy that denies camera/microphone/geolocation (Phase 7 voice will allow
   `microphone=(self)` in its own ADR). `vite preview` sets the identical CSP (a test compares
   them), so the e2e checks run under the production policy. Plain HTTP on loopback only; TLS
   with local certificates is Phase 16 (ADR 0006).
9. **Tests:**
   - `npm test` (Vitest, jsdom): role mapping and route guards for 5 roles × 5 areas, login /
     wrong password / return-to / sign-out, theme toggle (system/light/dark, per user, storage
     failure), translation key parity + placeholders + every used key exists + no hard-coded
     JSX text (positive control checked), RTL switch, red-flag banner, badges, approval panel,
     token contrast.
   - `npm run test:a11y` (Playwright + axe, WCAG 2.0/2.1 A+AA): login, patient chat, patient
     booking, front desk, clinician, admin and the gallery, in light and dark, English and Urdu
     (28 page runs); each also fails on any request that leaves the app's origin or any CSP
     violation. Plus: manual theme override, Nastaliq loaded from our origin with mirrored layout,
     reduced motion = 0, red-flag banner survives Escape.
   - `uv run pytest tests/web` (and the H17-C1 safety test): CSP strictness, gateway routes and
     headers, compose mount/port, vite CSP = gateway CSP, sources free of external origins, and a
     scan of the built bundle (`dist/`) for external URLs with an exact allowlist of non-fetched
     strings (XML namespaces, React/React Router error-text links, React Router's
     `http://localhost` parse base). Live: the CSP on real responses and `/api` through the gateway.

## Consequences

- The front desk, clinician and admin pages are empty, structured shells; Phase 6 part 2 adds the
  queue, takeover, callback queue, mock SMS outbox, identity verification and booking flows.
- `apps/web/dist` must be built before the gateway starts (`cd apps/web && npm ci && npm run
  build`); otherwise Docker creates an empty root-owned mount point.
- The patient disclosure text here is a UI string, not a template. Chat replies will still be
  approved templates through the output gate (rule 1); the UI never renders model output to a
  patient.
- Urdu UI strings were written by Claude Code and **need a native-speaker check** (like the
  template forms in ADR 0013/0018).
- npm audit reports GHSA-7mvr-c777-76hp for Playwright < 1.55.1 (browser downloads without TLS
  verification). Not reachable: browsers are never downloaded (`PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD`,
  cached Chromium 1148). Upgrading Playwright needs a new Chromium download (owner OK).
- Revisit the in-house i18n if plurals or more languages are needed.

## Evidence

- `npm test`: 111 passed. `npx playwright test`: 32 passed, 4 consecutive runs, 0 axe violations.
- `uv run pytest tests/web tests/safety/test_h17_alert_missed_in_ui.py`: 10 passed (live included,
  gateway up), 3 skipped (H17-C2/C3 placeholders for part 2, H17-C4 Phase 13).
- Live gateway, 2026-12-04: `curl -I http://127.0.0.1:28000/` → 200 with the CSP above;
  `/api/health` → `{"status":"ok"}`; `/api/auth/login` with an unknown user → 401.
- Build: JS 299 kB (93 kB gzip), CSS 16 kB; fonts Inter 2 × 24 kB, Nastaliq 2 × 158 kB (woff2).

## Amendment (2026-12-31, UI refresh 2; owner decisions)

- **Font:** Plus Jakarta Sans 6.0.2 (`@fontsource`, OFL-1.1, Latin 400/500/600/700, woff2 only) replaces Inter,
  which is no longer in the bundle. Noto Nastaliq Urdu is unchanged.
- **Icons:** `lucide-react` 1.98.0 (ISC), only the icons in use, bundled. The alternative, our own hand-drawn set,
  was dropped: too few pictures and uneven quality.
- **Colour themes:** Ocean (default), Lagoon, Lilac; colours only, kept per browser. Status and red-flag colours are
  the same in all three (H17-C1).
- **New screens, no new API:** `/staff/frontdesk/home`, `/staff/clinician/home`, `/staff/admin/home`, and a home
  section on `/book`. Sign-in still lands on the same pages as before. The admin home reads the three audited admin
  views once per visit and never polls. The patient home does not read visit summaries, because the server records
  each reading as shown to the patient.
- **Checks:** axe runs in the three themes, light / dark, English / Urdu, and at phone width.
  `E2E_OUT_DIR=dist-preview` checks a build without touching the live `dist/`.

## Amendment (2026-12-31, owner's review and stage 3 lists)

- Front desk, clinicians and nurses now land on their home page. The admin home reads its three audited views once per
  sign-in (kept in `sessionStorage`, cleared at sign-out).
- List pages share one set of parts (`docs/design/ui-guidelines.md` section 8a). Search, filters and sorting run in the
  browser on rows already loaded: no new API and no extra audited reads.
- The schedule's week view reads seven days with the existing one-day endpoint (seven requests, not audited reads).
- No new dependency. The Audit log and Templates pages stay placeholders: no endpoint serves their data.

## Amendment (2026-12-31, UI refresh 4)

- **Fourth colour theme, Plum** (light and dark, optional). Unlike the others it also has its own canvas, text, borders
  and shadows, for higher contrast. Ocean stays the default; Ocean, Lagoon and Lilac keep their colours.
- **Pop accent: orchid `#B81CCB` / `#EE82FA`, not the requested tangerine.** The owner asked for tangerine `#F97316`
  unless it could not stay distinct from the status colours. It cannot: its hue lies between amber and red, its CIEDE2000
  difference from the dark red flag is 16 (8 with deuteranopia), and white text on it is 2.8:1. Orchid keeps 30 or more
  from the main red, amber and green in both modes, also with protanopia and deuteranopia (`tests/contrast.test.ts`).
- **New tokens** `--color-cta*`, `--color-count-*`, `--color-nav-*`: the accent for controls is separate from the accent
  for structure. It is never used on a status, an alert or a stripe.
- **Home pages:** the red-flag box is now a tile of the same size as the others, first in the grid and the only filled
  one. H17-C1 does not ask for the full banner on home pages, so its test is unchanged. The banners, with their three
  audited actions (H17-C2), stay on the Live queue, in the server's order (H17-C3).
- No new dependency, endpoint, audited read or feature.
