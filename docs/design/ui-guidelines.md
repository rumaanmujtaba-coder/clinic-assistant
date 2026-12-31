# UI guidelines

- **Status:** v5 (2026-12-31, "UI refresh 4"): fourth theme Plum with one pop accent, tactile controls, summary figures on top of every
  page, one severity pill and a stripe per card, compact red-flag tile on home pages. v4 (2026-12-31, "stage 3"): list pages as cards with a toolbar, details and a "⋯" menu (section 8a). v3 (2026-12-31, "UI refresh 2"): three colour themes, home pages, app shell, Lucide icons, Plus
  Jakarta Sans (owner decisions of 2026-12-31). v2 (2026-12-30): the voice orb and `/call`. v1: Phase 1 (2026-12-01).
- **Source of truth:** `apps/web/src/theme/tokens.css` (and `palettes.css` for the optional themes). The gallery (`/staff/components`) shows the
  components in both themes and both languages.
- **Related:** [design-doc.md](design-doc.md) (surfaces, takeover, identity),
  [urdu-script-convention.md](urdu-script-convention.md) §4.5,
  [hazard-log.md](../safety/hazard-log.md) (H17, H05, H11), ADR 0006 (one React/Vite app).

## 1. Visual direction

**A modern, clean clinic app.** Off-white canvas, white rounded cards, soft shadows and plenty of space. Each
home page is a grid of self-contained cards: what is waiting, how many, and one click to the full page. The voice
orb on `/call` stays the one lively element. **No cultural patterns, motifs or ornamental symbols** (owner,
2026-12-31). The logo is a speech bubble with a plus.

- Neutral surfaces, **one accent colour per theme** and a "fresh" tint for counts and highlights (never a status).
- Depth: soft shadows in light mode, lighter surfaces in dark mode, one pale tint at the top of the page.
- Generous spacing for patients; staff consoles are denser.
- **Minimal, restrained motion** (fades and short slides only, ≤ 200 ms). Under
  `prefers-reduced-motion: reduce`, all durations become 0. Nothing flashes, and nothing loops,
  including alerts (WCAG 2.3.1), with three exceptions: loading spinners, the three "replying" dots in the chat, and the voice orb (section 9).

## 2. Design tokens (CSS variables)

Tokens live in one stylesheet as CSS custom properties. Components use tokens only, never raw
values. **Mode:** follows `prefers-color-scheme` by default. A manual toggle sets
`data-theme="light|dark"` on `<html>`, which overrides the system choice. Staff preferences are
stored server-side; patients' in a try/catch-guarded `localStorage`.

### Colour themes

**Ocean is the default; Lagoon, Lilac and Plum are optional** (theme menu, on every page). Each has light and dark. Only
colours and shadow strength differ: layout, components and every other token are shared. In light mode Ocean, Lagoon
and Lilac also share the canvas, cards and text; Plum has its own canvas, text and borders. The choice is kept per browser (`clinic.palette.v1`); without storage it lasts until the page is closed, and
the fallback is Ocean. Themes never change the status or red-flag colours.

| Token | Ocean light / dark | Lagoon light / dark | Lilac light / dark |
|---|---|---|---|
| `--color-accent` | `#0B5FBF` / `#7DB8FF` | `#07696E` / `#5FD0CF` | `#6A5A9C` / `#BFAEEA` |
| `--color-accent-soft` | `#DFEBFB` / `#17365A` | `#D6EEEE` / `#11403F` | `#EBE6F6` / `#3A3158` |
| `--color-fresh` | `#12B5C6` / `#4FD3DF` | `#6C72F1` / `#9BA0FF` | `#4FA0A8` / `#7CC4C8` |
| dark `--color-bg` / `-surface` | `#0B1420` / `#132132` | `#0A1618` / `#122427` | `#16131F` / `#211D2E` |

**Plum** (high contrast, calm, one pop accent):

| Share | Token | Light | Dark |
|---|---|---|---|
| 60% canvas | `--color-bg` / `--color-surface` | `#F5F3F5` / `#FFFFFF` | `#15121B` / `#211C2B` |
| 30% structure | `--color-text` / `--color-text-muted` | `#1E1B24` / `#4B4557` | `#F4F1F8` / `#C8BFD6` |
| | `--color-accent`: navigation, links, focus ring | `#6D28D9` | `#C4A7FF` |
| | `--color-divider` / `--color-border-control` | `#C9C3D1` / `#6E667C` | `#50465F` / `#9C91B1` |
| under 5% pop | `--color-cta` / `--color-on-cta` | `#B81CCB` / `#FFFEFF` | `#EE82FA` / `#2B0633` |
| | `--color-cta-soft`: selected card or figure | `#F9E6FC` | `#471A52` |

### The accent rule

- **The call-to-action tokens (`--color-cta*`, `--color-count-*`) are for controls only:** the main button, a pressed
  chip or segment, a selected row or figure, a count next to a menu entry. **Never on a status badge, an alert, a severity
  stripe or a chart.** `tests/refresh4.test.tsx` checks the stylesheets for this.
- In Ocean, Lagoon and Lilac they are the theme's own accent, so those themes look as before. Only Plum sets them apart.
- **Orchid, not tangerine** (owner's fallback rule). Tangerine `#F97316` lies between amber and red; next to the dark
  red flag `#FF6F61` the difference is 16 (CIEDE2000), and 8 with deuteranopia, and white text on it is only 2.8:1.
  Orchid keeps 30 or more from the main red, amber and green in both modes, also with protanopia and deuteranopia.
  `tests/contrast.test.ts` computes it.

### Colour (Ocean; the light neutrals are shared by all themes)

**Every text and UI pair, including badges and the focus ring, meets WCAG 2.1 AA in every theme and mode** (text
≥ 4.5:1, UI components and focus ≥ 3:1). `tests/contrast.test.ts` computes them.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--color-bg` | `#F6F8FA` | `#0B1420` | Page background |
| `--color-surface` | `#FFFFFF` | `#132132` | Cards, panels |
| `--color-surface-2` | `#ECF0F5` | `#1C2E43` | Raised or alternate rows, chat bubbles |
| `--color-divider` | `#DCE3EB` | `#2B4058` | Decorative dividers only (no contrast requirement) |
| `--color-border-control` | `#66768A` | `#7088A3` | Input and control borders |
| `--color-text` | `#101C2C` | `#E6EFF9` | Body text |
| `--color-text-muted` | `#475569` | `#A6B9CE` | Secondary text |
| `--color-accent` | `#0B5FBF` | `#7DB8FF` | **The one accent**: primary actions, links, focus ring, orb |
| `--color-on-accent` | `#FFFFFF` | `#06213F` | Text on accent (6.2 / 7.8:1) |
| `--color-accent-soft` | `#DFEBFB` | `#17365A` | Tint of the accent: live panel, key hint |
| `--color-on-accent-soft` | `#084A96` | `#C9E1FF` | Text on the tint |
| `--color-fresh` / `-soft` / `-fg` | `#12B5C6` / `#D8F4F6` / `#0A6070` | `#4FD3DF` / `#113E48` / `#8DE6EE` | Counts and highlights, never a status |
| `--color-warning-fg` / `-bg` | `#7A4E00` / `#FFF4DB` | `#F2C14E` / `#33260A` | Warning status (6.6 / 8.8:1) |
| `--color-ok-fg` / `-bg` | `#1B6B3E` / `#E6F4EC` | `#6FD39B` / `#0F2A1C` | Approved / healthy (5.8 / 8.4:1) |
| `--color-redflag` | `#B3261E` | `#FF6F61` | **Reserved** (section 3), unchanged in v2 |
| `--color-on-redflag` | `#FFFFFF` | `#2B0905` | Text on the red-flag fill (6.5 / 6.7:1) |
| `--color-redflag-fg` / `-bg` | `#8C1D18` / `#FDECEA` | `#FFB4AB` / `#3B1411` | Red-flag banner text / background (8.0 / 9.6:1) |

### Spacing, radius, typography, elevation, motion

| Group | Tokens |
|---|---|
| Spacing (4 px base) | `--space-1` 4 · `-2` 8 · `-3` 12 · `-4` 16 · `-5` 24 · `-6` 32 · `-7` 48 · `-8` 64 px |
| Radius | `--radius-sm` 10 (every control) · `--radius-md` 14 (rows, notes) · `--radius-lg` 22 (cards, dialogs) · `--radius-pill` 999 px |
| Font families | `--font-sans`: **Plus Jakarta Sans** (400, 500, 600, 700), then `system-ui, sans-serif`. `--font-urdu`: **Noto Nastaliq Urdu**, then Plus Jakarta Sans, `serif` |
| Font sizes | `--text-sm` 14 · `--text-md` 16 · `--text-lg` 18 · `--text-xl` 22 · `--text-2xl` 28 · `--text-3xl` 34 px (one per page: the live status). Patient surfaces use 18 px as the base size |
| Line height | Latin 1.5. **Urdu (Nastaliq) 2.0**, because its tall glyphs clip at Latin line heights. Urdu uses one size step larger than English (`--text-sm` is 16 px in Urdu). `--line-tight` (1.25, headings and large labels) becomes 2.0 in Urdu |
| Tactile | `--shadow-ctl` / `--shadow-ctl-hover` (controls), `--lift` -2 px (cards), `--lift-ctl` -1 px, `--press` 0.97 |
| Elevation | `--shadow-1` cards, `--shadow-2` the main panel, `--shadow-3` drawers and dialogs. In dark mode 1 and 2 are mostly a light top edge (depth comes from the surfaces) |
| Motion | `--motion-fast` 150 ms, `--motion-base` 200 ms, `--ease` `cubic-bezier(.2,0,0,1)`, `--motion-calm` 2400 ms (one breath of the voice orb, nothing else). All 0 ms under reduced motion |
| Touch | `--touch-min` 44 px (every button, input, select and chip, staff pages too), `--tabbar` 72 px, `--touch-key` 64 px (phone keypad keys) |
| Focus | `--focus-width` 3 px `--color-accent` outline, 2 px offset, always visible on keyboard focus |

### States of everything that can be clicked

| State | Look |
|---|---|
| Rest | 1 px border (`--color-border-control`), soft shadow, pointer cursor |
| Hover | 1 to 2 px up, stronger shadow, accent border |
| Pressed | scale 0.97 |
| Selected | filled with `--color-cta` (chip, segment) or `--color-cta-soft` with a `--color-cta` edge (row, figure), plus `aria-pressed` |
| Focus | 3 px ring, 2 px away from the control |
| Disabled, or a figure of 0 | flat, no lift, no pointer |

About 150 ms. Under reduced motion nothing moves. **Red-flag tiles and banners never move**, hover included.
Rows and widgets lift with `inset-block-start`, not `transform`: a transform would trap the fixed tooltips and menus.

## 3. Safety colours and status (hazard H17)

- **`--color-redflag` is reserved for emergencies and red flags.** It is never decorative, never
  used for destructive actions such as delete or reject (those use neutral buttons with
  explicit confirmation text), never for errors, and never in charts.
- **Every status is icon + text, never colour alone** (colour-blind safe). Examples: "⚠ Red
  flag", "✓ Approved", "✎ Draft", "⛔ Blocked by guard", "⏸ AI paused (human)".
- **Red-flag alerts:**
  - A full-width banner on a `--color-redflag-bg` fill with a 4 px `--color-redflag` start
    border, an icon and plain-language text: what, which patient, when.
  - On the Live queue, which can hold many: a card with an 8 px red stripe, a red edge and a solid red button
    instead of the filled box.
  - `role="alert"`.
  - Identical in both modes and unmistakable in both.
  - **Cannot be dismissed without an action**: *Take over*, *Assign to clinician* or *Call
    patient*. Each action is audited. No close button, no auto-hide.
  - Never shown as a toast. Toasts are for non-critical confirmations only.
- **One severity pill per card** (`SeverityPill`): Emergency, Urgent, Review or Info. "Red flag" is not said a second time.
  An emergency, and an urgent escalation, use the reserved red; any other urgent item is amber.
- **A stripe instead of a box:** the start edge of a card has the severity colour, always together with the pill.
- **Home pages:** the red flag is the first tile, as large as the others, and the only filled one with a thick red edge
  and a solid button. It says "20 open · 0 not yet actioned" and the newest reason, and opens a slide-over with the items.
- **Patient in an emergency (`/call`):** `PatientEmergencyNotice`, in the same reserved red with icon
  and text, `role="alert"` and no controls. While it shows, the call panel loses its tint and the
  orb shrinks and stops, so nothing competes with it.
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
- **Fonts:** Noto Nastaliq Urdu for Urdu, Plus Jakarta Sans for English. Both are **self-hosted** woff2 files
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
| DTMF keypad | 0–9, \*; 64 px keys; 0 (a person) is the accent key. **Always left to right**, in Urdu too |
| Voice orb | idle, connecting, listening, speaking, waiting, off (section 9) |
| Switch | on/off settings: a real checkbox drawn as a switch; the whole row is the 44 px target |
| Side panel / drawer | a 420 px column beside the page from 1200 px, a full-width drawer at the bottom below that. One scroll area, body-size text, newest first |
| Navigation | one `<nav>` per page; current page = tint + bold. Patients: a row, a bottom bar on phones (≤ 640 px). Staff: a sidebar that folds to icons (remembered per browser), a bottom bar with "More" at ≤ 860 px. Counts beside a link come from the lists that page shows; a list that cannot be read shows no count |
| Home card (`Widget`) | icon, title (a link that covers the card), count, next few rows. Loading = still bars; failed = says so and shows **no number** |
| Tile, chip, doctor row | patient shortcuts; pill filters and specialties with `aria-pressed`; first free time per doctor |
| Icons | Lucide, 1.75 px line, always `aria-hidden` beside text. Status symbols are not Lucide: they stay in the badge components |
| "Go to" (Ctrl/⌘ K) | staff: this role's pages, and the patient lookup for the front desk |
| Shortcut help | "?" or the header button; the one-key shortcut can be turned off (WCAG 2.1.4) |
| Slide-over | details beside the list from 1280 px (the page makes room), a card in the page below that |
| Live card (`card--live`) | tint and accent border for the one thing to act on: chosen time, waitlist offer |
| Responsive table | cells wrap; when there is less room than the columns need, each row becomes a card with its column names. No column is ever cut off |
| Quick replies | full-width buttons in chat; number options 56 px |
| Replying indicator | "The assistant is replying…", only while the assistant (not staff) has the chat |
| Emergency message in chat | the approved advice in the reserved red with icon and "Emergency"; the text is never changed |
| Offer countdown | time left, rounded down; display only, the server decides |
| Summary figures (`StatRow`) | the row a page leads with: icon, figure, name. Pressing one filters the list; pressing it again clears that. Only from data already loaded; a list that cannot be read shows **no figures**; a 0 cannot be pressed |
| Quick actions (`QuickLinks`) | pills at the top of the front-desk home for things to start |
| Segmented control (`Segmented`) | two or three views of the same data (day / week, by urgency / list) |
| Waiting time (`Waiting`) | "waiting 5 min / 2 days" beside the time; the exact time stays in the details |
| Count tiles (`stats`) | admin counts: number, then its name |
| Saved note | "✓" and text as a toast (7 s, takes no clicks, `role="status"`); with reduced motion it stays in the page. Never for anything critical |
| Loading | the word "Loading…" with still grey bars |
| Card | default, interactive, selected |
| Table | dense, sortable, sticky header, row status badge; keyboard row navigation |
| Status badge | Draft, AI draft, Approved, Rejected, Superseded, Red flag, Blocked by guard, Human takeover, Verified / Unverified; always icon + text. Soft pastel fills; **the red flag is the only solid badge**. Bookings: green Booked, amber Waiting / Missed, accent Time offered |
| Alert banner | info, warning, **red flag** (section 3), system degraded ("AI assistant unavailable; booking and callback still work") |
| Chat bubble | patient, assistant (template), staff (named); timestamp; `dir="auto"` |
| Approval panel | source pane ‖ draft pane, diff to previous version, citation chips, per-language approve (AVS), reject with reason, audit trail link |
| Patient banner | name, DOB, record id, verification status; sticky in staff views |
| AI disclosure bar | persistent on patient surfaces |
| Toggles | language (اردو / English) and light / dark (system / light / dark) in view in the header; colour themes in a menu that says "Theme" |
| Red-flag tile (home pages) | first in the grid (section 3). Slide-over: up to 10 items, not yet actioned first, then newest; Take over (front desk) and View. The full banners stay on the Live queue. In the menu: a small red count |
| Home grid (`bento`) | 1 column on phones, then 2, 3 and 4 by width; equal heights per row; 2 while a slide-over is open |
| Dialog | confirm (approve, takeover); focus-trapped |
| Empty state, citation chip | |

## 8a. Lists

Every page that shows a list uses the same parts (`apps/web/src/components/`). Tables stay only for figures that are
compared by column (admin counts, memory, limiter).

- **Row (`RecordList`)**: a card with a main line (name, phone or title, then pills), a quieter line of details, and
  the actions at the end. For screen readers it is a table with named columns. A click, or Enter, opens the details;
  up / down arrows move between rows.
- **Never split** an MRN, phone number, date or time over two lines (`.nowrap`, tabular figures).
- **Dates (`When`)**: "Today 15:59", "Yesterday 09:10", "Thu 24 Dec, 17:01"; the full date on hover and in the details.
- **Actions**: one button per row; the rest in "⋯" (`MoreMenu`, named after the row) and in the details. No stacked
  buttons.
- **Toolbar (`useList`)**: search, filters (chips up to five choices, a drop-down above that), sort, and always the
  count ("3 of 12 shown"), so a filter never hides rows unnoticed. It works on the rows already loaded and asks the
  server for nothing. A chosen filter stays visible even when no row has that value any more.
- **Alert lists** (Live queue, Escalations, Callbacks, Triage, Review queue): the reason in plain words is the title, then
  one pill; patient or "Not verified yet", channel and time are one quiet line; one compact button, the rest in "⋯".
  Live chats keep the patient as the title, because that list has no reason.
- **"New today" and "Older"**: the server's order is kept inside each group. Both are always open, and the heading of
  "Older" shows how many red flags are in it.
- **Safety**: the Live queue, Live chats and Escalations keep the server's order and offer no sorting (H17-C3). Search
  and filters never touch the red-flag banners. Callback groups always run from emergency down.
- **Triage**: a draft opens only when it is chosen; after a level is saved the next patient's draft does not open by
  itself, so a second click cannot confirm the wrong patient.
- **Review queue**: a draft that was opened stays loaded when hidden or filtered out, so an unsaved edit is not lost.
- **Details (`SlideOver`)**: section 8. It takes the focus and gives it back. Escape closes it, except while typing.
- **Codes in words**: reasons (`reasons.ts`), templates (`templates.ts`, `tpl.*`), services and states (`svc.*`,
  `code.*`). The raw code is behind a small "i" (hover, focus or tap); no dotted underlines. An unknown code keeps its own words.

## 9. The voice orb and the call page

- The orb is decorative (`aria-hidden`). **The state is always written in large text next to it**,
  in a polite live region. Each state also has its own picture, so it never depends on colour or
  motion. It pictures the call state, not the sound level.
- Listening and waiting: two slow breaths (under 5 s), then still. Only connecting and speaking
  repeat, and any key stops the assistant speaking. Reduced motion: still in every state.
- "Press any key to interrupt" sits directly under the status, in space that is always reserved, so
  the button below never moves. It is not shown when a key would not work.

## 10. Do and don't

| Do | Don't |
|---|---|
| One large element per page: what is happening, or what to do next | Several cards competing at the same size |
| Use tokens and logical properties (`inline`, `block`) | Raw colours, `left` / `right` |
| Use the tint for the one live area | Tint every card, or add gradients elsewhere |
| Say the state in words, with an icon | Rely on colour, motion or position alone |
| Keep red for emergencies and red flags | Use red for errors, delete or decoration |
| Keep space for things that appear, so buttons stay put | Let the layout jump while someone is on a call |
| Let Nastaliq have its line height, also in buttons and labels | Fixed heights around Urdu text |
| Mark free text with its script (`textLang`) so Urdu gets Nastaliq in the English UI | Show codes where plain words exist; keep the code in a tooltip |
