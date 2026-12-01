# UI guidelines

- **Status:** v1, Phase 1 (2026-12-01). **Document only**: the theme is implemented with the first
  screens in Phase 6. Extended later, not rewritten.
- **Related:** [design-doc.md](design-doc.md) (surfaces, takeover, identity),
  [urdu-script-convention.md](urdu-script-convention.md) §4.5,
  [hazard-log.md](../safety/hazard-log.md) (H17, H05, H11), ADR 0006 (one React/Vite app).

## 1. Visual direction

Clean, modern and slightly futuristic, but **calm and clinical**:

- Neutral surfaces and **one accent colour** (clinical teal-blue).
- Subtle depth: light shadows in light mode, lighter surfaces in dark mode.
- Rounded corners and generous spacing; staff consoles are denser.
- **Minimal, restrained motion** (fades and short slides only, ≤ 200 ms). Under
  `prefers-reduced-motion: reduce`, all durations become 0. Nothing flashes or loops, including
  alerts (WCAG 2.3.1).

## 2. Design tokens (CSS variables)

Tokens live in one stylesheet as CSS custom properties. Components use tokens only, never raw
values. **Mode:** follows `prefers-color-scheme` by default. A manual toggle sets
`data-theme="light|dark"` on `<html>`, which overrides the system choice. Staff preferences are
stored server-side; patients' in a try/catch-guarded `localStorage`.

### Colour

Contrast was computed for every text and UI pair below; **all meet WCAG 2.1 AA** (text ≥ 4.5:1,
UI components and focus ≥ 3:1).

| Token | Light | Dark | Use |
|---|---|---|---|
| `--color-bg` | `#F6F8FA` | `#0C1116` | Page background |
| `--color-surface` | `#FFFFFF` | `#131B23` | Cards, panels |
| `--color-surface-2` | `#EDF1F5` | `#1B2630` | Raised or alternate rows, chat bubbles |
| `--color-divider` | `#D5DDE5` | `#2A3644` | Decorative dividers only (no contrast requirement) |
| `--color-border-control` | `#7A8795` | `#6A7A8A` | Input and control borders (≥ 3:1) |
| `--color-text` | `#101820` | `#E6EDF3` | Body text (≥ 13:1) |
| `--color-text-muted` | `#4B5866` | `#A3B1BF` | Secondary text (≥ 6.4:1) |
| `--color-accent` | `#0A6C8F` | `#5CB8DB` | **The one accent**: primary actions, links, focus ring |
| `--color-on-accent` | `#FFFFFF` | `#06202B` | Text on accent (5.9 / 7.5:1) |
| `--color-warning-fg` / `-bg` | `#7A4E00` / `#FFF4DB` | `#F2C14E` / `#33260A` | Warning status (6.6 / 8.8:1) |
| `--color-ok-fg` / `-bg` | `#1B6B3E` / `#E6F4EC` | `#6FD39B` / `#0F2A1C` | Approved / healthy (5.8 / 8.4:1) |
| `--color-redflag` | `#B3261E` | `#FF6F61` | **Reserved** (section 3) |
| `--color-on-redflag` | `#FFFFFF` | `#2B0905` | Text on the red-flag fill (6.5 / 6.7:1) |
| `--color-redflag-fg` / `-bg` | `#8C1D18` / `#FDECEA` | `#FFB4AB` / `#3B1411` | Red-flag banner text / background (8.0 / 9.6:1) |

### Spacing, radius, typography, elevation, motion

| Group | Tokens |
|---|---|
| Spacing (4 px base) | `--space-1` 4 · `-2` 8 · `-3` 12 · `-4` 16 · `-5` 24 · `-6` 32 · `-7` 48 px |
| Radius | `--radius-sm` 6 · `--radius-md` 10 · `--radius-lg` 16 · `--radius-pill` 999 px |
| Font families | `--font-sans`: **Inter**, then `system-ui, sans-serif`. `--font-urdu`: **Noto Nastaliq Urdu**, then `serif` |
| Font sizes | `--text-sm` 14 · `--text-md` 16 · `--text-lg` 18 · `--text-xl` 22 · `--text-2xl` 28 px. Patient surfaces use 18 px as the base size |
| Line height | Latin 1.5. **Urdu (Nastaliq) 2.0**, because its tall glyphs clip at Latin line heights. Urdu uses one size step larger than English |
| Elevation | `--shadow-1` `0 1px 2px rgb(0 0 0 / .06)`, `--shadow-2` `0 4px 12px rgb(0 0 0 / .08)`. In dark mode, shadows become `none` and depth comes from `--color-surface-2` |
| Motion | `--motion-fast` 120 ms, `--motion-base` 200 ms, `--ease` `cubic-bezier(.2,0,0,1)`. All 0 ms under reduced motion |
| Focus | 2 px `--color-accent` outline, 2 px offset, always visible on keyboard focus |

## 3. Safety colours and status (hazard H17)

- **`--color-redflag` is reserved for emergencies and red flags.** It is never decorative, never
  used for destructive actions such as delete or reject (those use neutral buttons with
  explicit confirmation text), never for errors, and never in charts.
- **Every status is icon + text, never colour alone** (colour-blind safe). Examples: "⚠ Red
  flag", "✓ Approved", "✎ Draft", "⛔ Blocked by guard", "⏸ AI paused (human)".
- **Red-flag alerts:**
  - A full-width banner on a `--color-redflag-bg` fill with a 4 px `--color-redflag` start
    border, an icon and plain-language text: what, which patient, when.
  - `role="alert"`.
  - Identical in both modes and unmistakable in both.
  - **Cannot be dismissed without an action**: *Take over*, *Assign to clinician* or *Call
    patient*. Each action is audited. No close button, no auto-hide.
  - Never shown as a toast. Toasts are for non-critical confirmations only.
- AI-generated content in staff views always carries an **"AI draft"** badge until it is
  approved.

## 4. Urdu and right-to-left

- **Full RTL.** When the UI language is Urdu, `<html lang="ur" dir="rtl">`, and the layout
  mirrors through CSS logical properties (`margin-inline-start`, `inset-inline-end`, never
  left/right).
- Directional icons (arrows, chevrons, "send") are mirrored. Checkmarks, clocks and media icons
  are not.
- Each chat message gets `dir="auto"`. Latin drug names, numbers and times inside Urdu text are
  wrapped in `<bdi>`.
- **Fonts:** Noto Nastaliq Urdu for Urdu, Inter for English. Both are **self-hosted** woff2 files
  in the app bundle (OFL-1.1, listed in `docs/licences.md`). **No Google Fonts, CDN or any other
  outbound request** (rule 5, H11).
- The language switch (اردو / English) is visible on every patient screen.

## 5. Accessibility baseline (WCAG 2.1 AA)

- Contrast as in section 2, in both modes.
- Every function works by keyboard, in a logical focus order.
- Patient touch targets are at least **44 × 44 px**.
- Labels on every input; errors in text next to the field, not colour only.
- Chat history uses `aria-live="polite"`; red-flag alerts use `role="alert"`.
- **Approve never has a single-key shortcut.** It needs an explicit click and a confirmation.
- Text zooms to 200 % without loss.

## 6. Surfaces and their needs

| Surface | Users | Needs |
|---|---|---|
| **Patient chat / booking / voice** | Patients | Mobile-first; large touch targets; simple language; Urdu/English. **The AI disclosure is always visible** (a persistent bar: automated assistant, no medical advice, "Talk to a person"). The human button is always reachable. Verification steps are clear and short |
| **Front-desk console** | Front desk | Dense layout. A **live queue sorted by urgency, escalations pinned at the top**. Conversation view with transcript, red-flag reasons and verification status. A **Take over** button on every session. Callback queue. Mock SMS outbox (ADR 0008) |
| **Clinician workspace** | Clinicians | **Source next to the AI draft**, side by side (transcript or document region on one side, draft on the other). Edit inline; approve or reject with a reason. **Citations are clickable** and jump to the source span. A persistent patient banner (name, DOB, record id) (H05) |
| **Admin** | Admin | Service health and memory use against the ADR 0002 caps; AI quality (eval results, guard blocks, escalations); audit log viewer (read-only); template and FAQ approval |

## 7. Screens per phase

| Phase | Screens |
|---|---|
| 6 | Patient: chat, booking (find, book, reschedule, cancel), identity verification, AI disclosure bar, static fallback page. Staff: login, front-desk queue + conversation + takeover, callback queue, mock SMS outbox |
| 7 | Patient: browser voice call (mic permission, consent, call status, DTMF keypad, transfer). Front desk: live calls panel |
| 8 | Patient: intake form. Clinician: triage review |
| 9 | Clinician: consultation capture (consent step), note review (transcript ‖ draft) |
| 10 | Clinician: document review (document region ‖ extracted fields) |
| 11 | Clinician: Q&A panel with citations |
| 12 | Clinician: follow-up / referral approvals |
| 13 | Admin: health, memory, AI quality, audit viewer, template/FAQ management |
| 15 | Clinician: bilingual after-visit summary review (EN ‖ UR + back-translation). Front desk: waitlist |

## 8. Component inventory

| Component | Variants / notes |
|---|---|
| Button | primary (accent), secondary, ghost, **emergency action** (red-flag fill, used only inside red-flag alerts). Loading and disabled states |
| Input | text, textarea, select, date/time picker, one-time-code input, phone, search |
| DTMF keypad | 0–9, \*, #; large targets; also used for verification digits |
| Card | default, interactive, selected |
| Table | dense, sortable, sticky header, row status badge; keyboard row navigation |
| Status badge | Draft, AI draft, Approved, Rejected, Superseded, Red flag, Blocked by guard, Human takeover, Verified / Unverified; always icon + text |
| Alert banner | info, warning, **red flag** (section 3), system degraded ("AI assistant unavailable; booking and callback still work") |
| Chat bubble | patient, assistant (template), staff (named); timestamp; `dir="auto"` |
| Approval panel | source pane ‖ draft pane, diff to previous version, citation chips, per-language approve (AVS), reject with reason, audit trail link |
| Patient banner | name, DOB, record id, verification status; sticky in staff views |
| AI disclosure bar | persistent on patient surfaces |
| Toggles | language (اردو / English), theme (system / light / dark) |
| Dialog | confirm (approve, takeover); focus-trapped |
| Toast | non-critical confirmations only |
| Empty state, skeleton loader, citation chip | |
