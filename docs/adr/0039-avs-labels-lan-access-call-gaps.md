# ADR 0039: Neutral test labels and "Draft again" in the after-visit summary, clinician-only review queue, LAN access over HTTPS, and the remaining call gaps

- **Status:** Accepted (owner brief 2026-12-24; owner decisions the same day, §8-§10). Waiting on
  the owner for:
  - the native-speaker check of the new Urdu strings (templates, web, curated TTS words);
  - the certificate, the `nginx -t` pre-check and the gateway restart with the LAN override (§4).
- **Date:** 2026-12-24
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Builds on:** ADR 0015 / 0016 (network isolation, H11-C1), ADR 0019 (web app, gateway, CSP),
  ADR 0025 / 0026 (speech, calls), ADR 0029 (phonetic matching), ADR 0032 (booking by call),
  ADR 0034 (after-visit summary), ADR 0037 (password reset). Nothing in them is undone.

## Context

Owner items D-1..D-3 (summary and menus), L-1..L-5 (LAN access) and K-1..K-3 (calls). Rules:
1 (no diagnosis to a patient; every outbound message checked), 3 (draft -> approved), 4 (audit),
5 (no outbound calls; only the gateway may face the LAN), 6 (synthetic data), 7 (safety tests),
12 / 14 (secrets), 15 (no 4B model: none was used; no model was called this session).

## Decision

### §1 D-1: patient-facing test labels (`services/visit_summary/order_labels.py`)

- A curated table maps an order to a neutral KIND by its code (`diabetes`, `hiv`, `thyroid` ...)
  or its exact, normalised display name: blood, urine, stool, swab, X-ray, scan, ECG. Each kind
  has EN / UR, singular / plural ("a blood test" / "blood tests"; "خون کا ٹیسٹ" / "خون کے ٹیسٹ").
- Anything not in the table is "a test ordered by your doctor" / "ڈاکٹر کا لکھا ہوا ٹیسٹ". There
  is no keyword guessing: a new test name is added on purpose.
- The composed summary AND the facts given to the drafting model use only the labels. The
  clinician still sees the recorded names and the labels used (`facts.tests`, `facts.test_labels`).
- The checks (structure, AVS result checks, detectors, guard B) are unchanged.

### §2 D-2: "Draft again"

- `POST /reviews/visit-summaries` now drafts only the languages that have no draft or approved
  text. After a rejection the visit is listed again ("Draft again", with the rejection reason);
  with English approved and Urdu rejected, only Urdu is drafted. Both live: 409 as before.
- Every text shows the same visit's last rejected text in that language: the reason, and a line
  diff (`previous_rejected.changes`).
- A new text word-for-word identical to a rejected one is flagged (`identical`), audited
  (`visit_summary.redraft_identical`), and approving it needs
  `{"confirm_identical_to_rejected": true}` (409 `identical_to_rejected` otherwise; the
  confirmation is recorded in `visit_summary.delivered`). The web page shows a warning and a
  confirmation box.

### §3 D-3: the review queue is for clinicians only

- "Review queue" is hidden from nurses (front desk never had it). A nurse's home is Triage.
- A nurse or front-desk user opening `/staff/clinician/reviews` sees one "Clinicians only"
  notice and the page calls no `/reviews` API (no repeated warnings). Other roles are redirected
  home as before. The API (403) and the database still refuse non-clinicians.

### §4 L-1 / L-3: LAN access over HTTPS (off by default)

- `deploy/compose.lan.yaml` (an override, like the 4B one) adds to the GATEWAY only:
  `deploy/gateway/lan-tls.conf`, the read-only certificate folder `../.local/gateway-tls`, and
  one port, `10.170.1.132:28443 -> 8443`. Every loopback port (28000, 25432, 26379, 28080) is
  unchanged. Without the override nothing changes.
- The TLS server serves exactly the loopback web server's locations (static app, `/api/`,
  `/voice/`) with the same CSP and headers, plus HSTS, `proxy_cookie_flags ~ secure httponly
  samesite=strict`, TLS 1.2 / 1.3 only, no session tickets. Plain HTTP sent to the TLS port gets
  a 301 to the fixed HTTPS URL (nginx 497; the Host header is never echoed). The microphone on
  `/call` works because the origin is secure (`Permissions-Policy microphone=(self)` unchanged).
- `scripts/gateway/make_lan_cert.sh` (openssl, offline) makes a small local CA in
  `.local/lan-ca/` (never mounted) and a server certificate for `IP:10.170.1.132` in
  `.local/gateway-tls/`. `.local/` is gitignored.
- **H11-C1 (owner-approved narrow exception, L-3):** the gateway alone may publish exactly
  `10.170.1.132:28443:8443`, only together with the LAN conf and the read-only certificate
  mount, and the LAN conf must listen only on `8443 ssl`, use TLS 1.2/1.3, carry HSTS, take its
  certificate from the mount and route only to `clinic-backend` / `clinic-voice`. Every other
  H11 condition is unchanged. New tests reject: the port on another service, plain HTTP or
  Postgres on the LAN address, `0.0.0.0`, a missing conf, a writable certificate mount, and
  ten breaches of the conf itself.
- **Known limit:** browsers ignore HSTS for an IP-address host; the redirect on the TLS port is
  what moves a mistyped `http://` to HTTPS. Port 80 is not used (the exception is the TLS port only).

### §5 L-2: cookies, lockout, rate limit

- The app sets no cookies (bearer tokens in session storage). The LAN server forces any cookie
  to Secure / HttpOnly / SameSite=Strict.
- **Lockout (all origins):** 5 failed sign-ins for one username within 15 minutes -> 429
  `locked` (Retry-After 900) without checking the password, until the window passes, a
  successful sign-in or a password reset. Counted by `clinic.login_failures_recent()` (SECURITY
  DEFINER, count only; the backend role still cannot read the audit log, H15-C1) over the
  existing `auth.login_failed` rows (username sha256 only). Locked attempts are audited
  (`auth.login_locked`). Unknown usernames lock the same way (no account enumeration).
- **Rate limit (LAN origin):** sign-in requests 10 per minute per client address, burst 5, 429.
- Migration **0026** (`0026_lockout_keypad_offers`): three partial indexes on `audit_log`, the
  function, and the two K-2 offer kinds. Nothing is updated or deleted in the audit log.

### §6 L-4 / L-5

- `scripts/db/add_staff.py`: front desk, nurse, clinician, admin. Hidden prompt typed twice,
  at least 12 characters, not the username or display name; existing usernames refused
  (deactivated ones are never re-used); username stored lower-case; audited `user.created`
  (role, tool, who ran it), never the password; interactive only; refused in production.
- `docs/guides/lan-access.md`: the URL, installing / accepting the certificate (fingerprint
  check), getting an account, lockout, the microphone, and the administrator's on/off commands.

### §7 K-1: doctor names said in Urdu (`services/voice/provider_match.py`)

- Uses the provider list only (`display_name` and the seeded `display_name_ur`). Scores: full
  name exact in either script (4); full name phonetic over a run of the caller's words,
  similarity >= 0.8 on the ADR 0029 consonant skeletons, name skeleton >= 4 letters (3); surname
  exact (2); surname with the same skeleton, >= 3 letters (1). A tie = no match. Short names
  ("Ali", "Khan") never match fuzzily.
- Measured on the synthetic name tables: with the stored Urdu form, every sampled doctor is
  found; WITHOUT it (transliteration alone), 248 / 300 found, 52 not sure (asked as before),
  0 wrong doctor. Ordinary Urdu speech matched no doctor in the tests.

### §8 K-2: keypad booking by kind of doctor and day

- Key 1 (book) -> identity (as before) -> kind of doctor (fixed-text pages of 3:
  general / internal medicine / children; women's health / heart / skin; 9 = the other page,
  0 = a person) -> up to 3 days with free times (9 = later days, back to the first after the
  last) -> the free times that day (as before) -> read-back -> "yes" -> booked.
- Each day is read from a free slot row (`slot_time_slots`, `date` slot type): no new slot
  type, no free text. A kind with no free day -> the existing "no free times" path (front desk
  callback queue). Spoken answers ("next", "the first one", "اگلا", "پہلا") work too.
- New templates: `voice.specialty_menu_1`, `voice.specialty_menu_2`, `voice.day_choice_1..3`,
  `voice.days_choose`. Until both kind-of-doctor menus are approved, key 1 offers the free
  times straight away (the earlier behaviour).
- **Owner decision 2026-12-24:** five of six approved; guard B refused `voice.days_choose`
  ("For later days, press 9. To speak to a person, press 0."), most likely the known weakness on
  short call-control lines. Re-worded once, with context, as for `voice.not_understood` v2: "Which
  day would you like for your appointment? Press the number for that day, or press 9 to hear more
  days. To speak to a person at the clinic, press 0." (+ Urdu display and TTS). No override.
  **Until the day menu (the three day lines and `voice.days_choose`) is approved, choosing a kind
  of doctor goes straight to that kind's nearest free times** (the earlier approved flow), never
  to silence and never to a day menu without its closing line
  (`test_day_menu_not_approved_offers_the_nearest_times`). The re-wording was approved by
  guard B (owner, 2026-12-24); the day menu is live once the backend runs this code. Specialties outside the two pages (ENT, orthopaedics, psychiatry,
  endocrinology) are booked by speech or through the front desk.

### §9 K-3: Urdu staff replies during a call takeover (`services/voice/urdu_tts.py`) - OFF by default

- Urdu-script text is converted to the Devanagari form the Urdu voice reads: words the
  clinic's approved templates already speak (a lexicon of ~290 words built from the catalog's
  own display / TTS pairs, plus a curated list), other words letter by letter (short vowels
  are unwritten, so approximate).
- Refused with a reason staff can act on (422 `voice_urdu_not_convertible`, audited
  `voice.staff_urdu_refused`, localised in the console): Latin or Devanagari letters mixed in;
  unreadable characters (emoji); more than half the words outside the lexicon.
- Checked exactly like English staff text (detectors + guard B on the text as written); the
  deterministic detectors also run on the spoken form. The call speaks the converted form with
  the Urdu voice.
- **Rule-7 change, owner-approved 2026-12-24:** `tests/voice/test_takeover_api.py` (safety) now
  covers both states. Off (the default; the env variable is unset in the test): Urdu text on a
  call is refused with 422 `voice_english_only`, exactly as before. On: a new safety test,
  `test_voice_takeover_urdu_staff_text_with_k3_on`, checks that Urdu staff text gets the same
  deterministic checks and guard B as English (a dose is blocked), is refused with the reason and
  audited when it cannot be converted, and is spoken by the Urdu voice from the converted form
  only when it converts.
- **K-3 stays OFF** until a native Urdu speaker has listened to converted samples (owner
  decision); then `CLINIC_VOICE_STAFF_URDU=1` in `deploy/.env` (no compose change).

### §10 "You have sugar": a deterministic rule (owner decisions 2026-12-24)

- Gap: "You have sugar" / "آپ کو شوگر ہے" / "aap ko sugar hai" (sugar = diabetes colloquially)
  was caught only by guard B. ("Your sugar is high" is already a result disclosure, H03-C11.)
- Built: a `content.diagnosis` pattern in `services/safety/detectors.py` for "you have / you've
  got (high blood) sugar", "you're diabetic", "sugar patient / شوگر کے مریض", Roman Urdu
  "aap ko / aapko / tumhe ... sugar", Urdu script "آپ کو / انہیں ... شوگر", Devanagari through the
  existing transliteration; not "sugar test / sugar-free / sugar readings". A new safety test
  file H03-C15 (19 diagnoses blocked without a model, 8 look-alikes pass, the gate blocks it,
  no catalog form trips it). H03-C3 and H03-C11 still pass.
- First held by rule 7: `tests/safety/test_h20_devanagari_blind_spot.py::
  test_h20_c3_non_devanagari_behaviour_unchanged` failed. The golden pins the detector patterns'
  hash, and one synthetic text, a doctor's question in `datasets/consultations` train
  ("Aap ko sugar kitne saal se hai?", "how many years have you had sugar?"), is newly classed
  as a diagnosis.
- **Owner rule-7 approval (2026-12-24), with a condition:** the golden may be updated, but the
  rule applies ONLY to patient-facing outbound text (templates, staff messages to patients,
  after-visit summaries, staff text on a call), never to clinician-facing text (consultation
  transcripts, notes, Ask-the-record) or to inbound patient messages.
- **Golden diff: two lines** in `tests/fixtures/normalise_golden.json`, the
  `detectors_without_devanagari` pattern hash and the one consultation case. For that case
  only the detector codes changed (`[]` -> `["content.diagnosis"]`); fold, normalise,
  language and the red-flag route and hits are identical (checked by recomputing each part
  with and without the rule). The two entries were replaced in place, not regenerated with
  `--write`, which would have added texts written since the golden was made (as ADR 0037 §3).
- **The condition, tested (H03-C15):** an allow-list test pins every runtime module that may
  run the detectors (outbound gate, template approval and its overrides, staff-message
  checks, staff text in a taken-over chat or call, after-visit summary checks) and every
  caller of the staff-message checks; none is in Ask-the-record, triage, intake, speech,
  the red-flag engine, the inbound check or the chat engine's inbound path. A new importer fails
  until it is reviewed. By behaviour: the same sentence in a consultation record and in an
  Ask-the-record answer quoting it is returned unchanged; inbound "I have sugar" /
  "mujhe sugar hai" / "مجھے شوگر ہے" routes as before.

## Consequences

- No condition name reaches a summary through a test name; re-drafting is useful again.
- LAN staff use the app without a VPN; the LAN surface is one TLS port on the gateway.
- Keypad-only callers can choose a kind of doctor and a day.
- Follow-ups: the native-speaker check; listening to K-3 output before switching it on; the
  the "sugar" rule's scope (§10) for any new outbound path; an "any doctor" keypad option if the owner wants
  one (it would need a fourth option or a page).

## Evidence

- `pytest -m "not live"`, vitest, pre-commit: see PROGRESS.md (session handoff 2026-12-24, ADR 0039).
- New tests: `tests/visit_summary/test_avs_neutral_labels.py`, `tests/api/test_login_lockout.py`,
  `tests/db/test_add_staff.py`, `tests/web/test_gateway_lan.py`, the L-3 tests in
  `tests/safety/test_h11_phi_leaves_premises.py`, `tests/voice/test_provider_match.py`,
  `tests/voice/test_k2_keypad_choices.py`, `tests/voice/test_k3_urdu_staff_call.py`; web:
  `reviews-d2d3`, `login-lockout`, `k3-urdu-call-refusal`.
