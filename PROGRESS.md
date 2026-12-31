# Progress

## Session handoff (2026-12-31, UI refresh 4: Plum, tactile controls, summary figures; NOT live)

**Done (web code and docs only; on top of `ui-refresh3`, which is live):**
- Fourth theme **Plum**, light and dark. Its pop accent is orchid, not tangerine (reason: ADR 0019, amendment UI refresh 4).
- Every control has a border, shadow, lift, pressed state and a 3 px focus ring, in all themes.
- Pages lead with summary figures that filter the list. Alert lists: reason as title, one severity pill, a stripe,
  "waiting 2 days", "New today" / "Older", one button plus "⋯".
- Home pages: the red-flag box is a tile, first in the grid; it opens the newest items in a slide-over.
- SMS simulate card on top of the outbox. "Add a patient" on the Waitlist opens in a panel.
- Rules: `docs/design/ui-guidelines.md` v5.

**Checked:** 854 web unit tests, `tsc`, H17-C1, and 995 browser tests (axe in all four themes, light / dark, EN / UR,
desktop and phone width) on the build in `apps/web/dist-preview`; pre-commit.

**During the work H17-C1 failed once:** one new rule in `components.css` named the red-flag banner class. The rule was
moved to `alerts/redflag.css`; the safety test was not changed.

**Tests changed on purpose (not safety tests):** three in `frontdesk.test.tsx` and `refresh2.test.tsx` described the old
layout (pill order, "Simulate reply", the home box). New: `refresh4.test.tsx`.

**Limits (each would need a backend change):** the Waitlist cannot show "booked today" (the endpoint returns only waiting
and offered entries). Replying "2" to an offer is not a decline: the server sends it to the front-desk queue. Callbacks
have no due time, so "overdue" means "asked before today".

**Not checked:** the full Python test suite (web-only session); nobody but Claude Code has looked at the pages.

**Waiting for the owner:** deploy, a look at the pages, and a native-speaker check of 72 new or changed Urdu strings
(last section of `docs/design/urdu-strings-to-check.md`).

## Session handoff (2026-12-31, UI refresh stage 3: list pages; NOT live)

**Done (web code and docs only; includes the review fixes below):** every list page uses one layout: cards, a toolbar
(search, filters, count; sort where it is safe), one button per row plus "⋯", details beside the list, short dates,
plain words for codes. Waitlist, Callback queue, SMS outbox, Schedule (day tiles and a week view), Live queue, Live
chats, Messages, Patient lookup, Triage, Escalations, Review queue, Service health, AI quality. Rules:
`docs/design/ui-guidelines.md` section 8a. Same data and actions, no API change.

**Changed on purpose:** a triage draft is opened from the list, one at a time, and the next never opens by itself.
Live queue, Live chats and Escalations cannot be sorted (the server's order keeps emergencies on top).

**Limits:** Operations keeps its count tiles and figure tables. Audit log and Templates pages are still placeholders
(no endpoint). The week view makes seven requests.

**Waiting for the owner:** deploy (`apps/web`, after a backup of `dist`), a look at the pages, native-speaker check of
the new Urdu strings (`docs/design/urdu-strings-to-check.md`). Until the deploy, `tests/web/test_gateway_web.py` reads the old live `dist`.

## Session handoff (2026-12-31, UI refresh 2: owner's review fixes; NOT live)

UI refresh 2 (`2f6a164`) is **live** (deployed by the owner). On top of it, web code only:
- Light / dark switch in view in the header; the colour themes are in a menu that says "Theme".
- Home pages: ONE red-flag box on top (waiting ones first, then newest; three shown; reason in plain words). "Take
  over" is front desk only: clinicians and nurses have no such endpoint. The full banners stay on the Live queue.
- Reason codes in plain words, EN and UR, everywhere (`apps/web/src/reasons.ts`); `X` and `classifier.X` are one
  reason; a denied symptom (`X.negated`) stays apart; the raw code is a tooltip.
- Menu: a small red count next to Live queue. Front desk, clinicians and nurses land on their home page.
- Admin home reads its three audited views once per sign-in. Urdu says "معاون" for "assistant".

## Session handoff (2026-12-31, UI refresh 2, all pages; LIVE)

**Done (web code, docs, one test and the licence manifest):** `docs/design/ui-guidelines.md` v3, ADR 0019
amendment.
- Three colour themes: Ocean (default), Lagoon, Lilac, each light and dark; kept per browser. The first pair of
  directions (cultural motifs) was rejected by the owner and removed.
- Plus Jakarta Sans replaces Inter; Lucide icons; one set of control sizes and corners; soft badges, with the red
  flag as the only solid one.
- Home pages: front desk, clinician / nurse, admin (`/staff/<area>/home`), and a patient home on `/book`.
- Folding sidebar, bottom bar on phones, menu counts (front desk), "Go to" (Ctrl K), shortcut help, slide-over for
  escalation details, "saved" toasts.

**Checked:** 550 web unit tests, `tsc`, H17-C1, and axe in Chromium (three themes x light / dark x EN / UR on every
page listed in `e2e/a11y.spec.ts`, plus phone width), on the build in `apps/web/dist-preview`.

**Until it is deployed**, `tests/web/test_gateway_web.py::test_built_bundle_has_no_external_urls` fails: it reads
`apps/web/dist`, which is still the old live build with Inter. The same check passes on the new build.

**Not checked:** nobody has looked at the pages by eye; the full Python test suite was not run (web-only session).

**Waiting for the owner:** visual check; deploy (`npm run build` in `apps/web`, after a backup of `dist`);
native-speaker check of the 73 new Urdu strings; whether staff should land on the new home page after sign-in (they
still land on the same pages as before, because existing tests fix that).

**Limits (each would need a new endpoint or a backend change):** no read / unread state for patient messages (a plain
count is shown); the patient home gives no visit-summary count, because reading them is recorded as "shown".

## Session handoff (2026-12-30, UI refresh stages 1 and 2)

**Done (web code and docs only; `docs/design/ui-guidelines.md` v2):**
- Stage 1: tokens and `/call`. Direction approved by the owner, with changes: "What the assistant
  heard" is wider, body-size, newest first, in plain words, with used / ignored labels and the raw
  code in a tooltip. **Live** (web build of d0c9437).
- Stage 2: every other page (patient, front desk, clinical, admin, shared parts). **NOT live**:
  the gateway serves `apps/web/dist`, so `npm run build` there is the deploy (owner's step).
- Backups of the live build: `~/clinic-web-dist-backup` (before the refresh),
  `~/clinic-web-dist-backup-stage1`.

**npm audit:** 2 high, one issue (GHSA-7mvr-c777-76hp, Playwright < 1.55.1 downloads browsers
without checking the certificate). Test tool only, not in the built app, and browsers are never
downloaded here (ADR 0019). Not fixed: the fix needs a new Playwright and a Chromium download (owner).

**Not checked:** no browser, Playwright or axe run (session rule); the H17-C1 pytest was not run (a
search for its rules found no misuse).

**Waiting for the owner:** visual check, stage 2 deploy, native-speaker check of the new Urdu
(`call.heard.*`, `call.why.*`, `call.meant.*`, `chat.replying`, `waitlist.offer.left*`,
`waitlist.offer.maybeEnded`).

## Session handoff (2026-12-29, ADR 0041 seamless calls, deployed at a77d855)

**Done** (migration 0028; prompt `call-nlu-30b-v2`)
- Session V's work committed on its own (6fbbfd7), with one fix: only the first 60 doctors of the
  alphabet reached the understanding call.
- Doctors: EN / UR / Roman Urdu word list, eye doctors, nearest days, third keypad page, dev seed
  script (`scripts.db.seed_specialties`, not run on the dev DB by Claude Code).
- Opening: one short sentence that is never cut, then the consent question; any key stops it; 1 / 2 or a
  clear yes consents. Everywhere a key stops everything except the emergency advice.
- Silent calls end politely; one staff request and one callback entry per call.
- "Did you say Friday?", then a specific question, then keypad options; words that go on after our
  audio are a turn; "Show what the assistant heard" on /call (never in production).

**Owner decisions (2026-12-29, second message)**
- Understanding call: 4 s per attempt inside the same 5 s total, only for that call; "one moment
  please" at 1.5 s. `test_h18_c5_safety_attempt_timeout_per_channel` extended with permission.
- Urgent notice v2: rejected; v1 and its safety test unchanged.
- The consent test change (U-4) is accepted.
- Claude Code announces every call to the shared 30B first, including small tests.
- New dev tool `scripts.db.close_loop_requests` (run by the owner: 1,325 closed). Correction: of 1,396 staff requests, the
  silent-call loop made 1,325 repeats in 5 calls; the rest are real requests, 30 of them
  emergencies, and are never selected.

**NLU dev evaluation:** valid, 150/150 answered. Intent 71/82 on the examples and 42/68 on the calls
dev split; date 16/16, specialty 17/17, option 19/21, doctor 5/7. **Wrong action 1/82 (target 0)**:
"subah wala"; second run also 1/82, "the one on Thursday". Fixed in general: only the caller's own
words narrow a choice (ADR 0041, Evidence). **Third run with that fix: 0/82**; 5/82 asked back. Latency p50 1.94 s, p95 2.11 s:
the 1.2 s voice target is missed, and "one moment please" will play on nearly every spoken request.

**Tests:** see the commit messages. No Docker change, no live DB write, no 4B model.
About 16 short synthetic diagnostic calls to the shared 30B were not announced (reported).

**Deployed by the owner at a77d855:** DB 0028, `seed_specialties` run, backend, voice, ASR and web.

**Waiting for the owner**
1. Approve 8 re-worded templates (guard B refused the first wording; 18 of 26 are approved). No
   rebuild or restart is needed. Fallbacks until then: ADR 0041, "Template approval".
2. Call test, and a native-speaker check of the new Urdu.

## Session handoff (2026-12-28, ADR 0040 complete, superseded by the entry above)

**Done (items 1-9, T-a, L-1..L-3; ADR 0040; migration 0027)**
- One understanding call, references, clarifying questions, out of scope / abuse, for chat and
  calls, with unit tests (EN / UR, voice and keys, model unavailable).
- "Did you mean Dr X?": on a call only after identity (`voice.clarify_doctor`, PHI template); in
  chat a card. A first name alone is asked back.
- Key-only interruption by default; "Let me interrupt by speaking" switch and "Press any key to
  interrupt" hint on /call. Speech over the assistant is safety-checked but not acted on.
- Whisper priming built, OFF (`CLINIC_VOICE_ASR_PRIMING`); needs measuring first.
- T-a: rules judge intake button answers (`services/intake/urgency.py`). Train / dev on the 30B:
  recall 52/52 and 99/99 before and after, no emergency lowered (table in ADR 0040). Owner
  2026-12-28: "severe, today" is URGENT live (notice, same-day offer, staff alert; intake goes on).
- E-5: `*` replays the menu at once, without a model, also in keypad mode.
- E-15: two AI-unavailable moments (11:18:48, 11:20:29 PKT) were the T-a runs; the later keypad
  calls were consent timeouts (keys pressed before the question ended, V-1). Announce model runs.
- E-7 and anything after it: the owner's message was cut off at "skin doctor / women's"; NOT done.
- Seen, not changed: after a consent timeout a silent call repeats "transfer" and a staff request
  every 14 s until it is closed (call of 11:35 PKT).
- L-1 "Show ended"; L-2 one banner and row per conversation; L-3 "Needs review" label.
- Fixed on the way: in chat, re-asking a cancel / change read-back fell back to the menu.

**Tests:** `pytest -m "not live"` 2518 passed, 28 skipped, 0 failed; web vitest 28 files / 262
tests passed, tsc clean; pre-commit clean. No live, Playwright or load tests; no Docker changes; no
4B model (rule 15 not triggered); the shared 30B only for the T-a train / dev check.
Changed non-safety tests: spoken-interruption setup (5), T-a (`test_a11_*`, `test_phase8`,
`test_c_owner_chat_findings`, `test_triage_visibility`), L-1 (`test_live_chats_ended`), queue label (`frontdesk.test.tsx`).
No safety test was edited.

**Waiting for the owner**
1. 8 of 10 templates are approved. Approve the two re-worded ones (one re-wording, no override):
   `export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve --approver rumaan --keys chat.clarify_doctor voice.abuse_warning`
2. Then: commit, push, step-0 check, DB to 0027, backend build, `up -d --no-deps backend voice`,
   web build. clinic-asr needs a restart only when priming is to be measured.
3. NLU dev evaluation (owner-run, NOT run yet): `export $(grep '^LLM_URL=' deploy/.env) && uv run
   python -m eval.shared.nlu_dev_eval`.
4. Native-speaker check of the new Urdu (templates and web).

## Session handoff (2026-12-24, ADR 0040 WIP, owner disconnected; superseded by the entry above)

Stopped early at the owner's request. Nothing deployed, no model called (rule 15 not triggered),
the NLU evaluation was NOT run. ADR 0040 itself is not written yet.

**Items 1-9**
1. NLU (one constrained 30B call): **partly done.** `services/chat/nlu.py` (prompt
   `call-nlu-30b-v1`, JSON schema, temperature 0; intent + confidence + option id + doctor id +
   specialty + date EXPRESSION + time / part of day; dates computed in code; the deterministic
   parser wins; digit runs of 6+ masked). `services/chat/understanding.py` (`NluMixin`, used by
   chat and calls): references resolved in code against the offer on the line and the verified
   caller's own appointments; a yes / no only the model heard never confirms (re-asked);
   unresolved -> clarifying template. Wired: `ChatModels` now builds `NluClassifier` instead of
   `IntentClassifier`; `ChatEngine._turn` passes the call state; `_nlu_act` runs AFTER the
   safety checks and before `_act`. Missing: dedicated unit tests for nlu.py / understanding.py
   (state-machine flows EN / UR, voice and keypad, AI unavailable); the existing 722 chat + voice
   tests pass with it.
2. Doctor names: **partly done.** `provider_match.best_provider` (score) + `nlu.resolve_doctor`
   (strong phonetic match or model agreeing -> ok; otherwise "Did you mean Dr X?"; name minted
   by the new `provenance.provider_slots`). Double Metaphone not added (would be a new dependency
   + ADR; the ADR 0029 skeleton is used). Whisper priming: **not started** (plan: an ASR
   `{"type":"prompt"}` control with provider names / specialties / clinic words, finals only,
   OFF by default until measured on the ASR dev set, because priming can bias red-flag words).
3. Out of scope / abuse: **built, untested.** Out of scope at most twice in a row, then a person;
   abuse: one warning, then staff. Clinical questions unchanged.
4 + 5. Turn-taking / key-only barge-in: **partly done, NOT in the code.** Saved as
   `docs/wip/adr0040-keyonly-barge-in.patch` (orchestrator + app: spoken barge-in off by default,
   `barge_mode` control, replies held while the caller speaks, emergency batches never held).
   It breaks the existing spoken barge-in tests (e.g. `tests/voice/test_orchestrator.py::
   test_barge_in_stops_playback_and_listens`), which need `o.speech_barge = True` in their
   setup. Before applying, check which of them are safety-marked (rule 7: owner approval).
   Web toggle and "Press any key to interrupt" hint: not started.
6. Confirmations echo DB details: existing read-backs already do; nothing new.
7. Safety order: unchanged (NLU only after rules + classifier + guard B; cannot lower anything).
8. Chat uses the same engine: yes (mixin); chat card for `doctor_confirm` not in the web app yet.
9. Dev set + eval script + metrics-spec: **not started.** Not run.

**Also in this commit:** migration **0027** (offer kind `clarify_doctor`; event kinds
`barge_mode`, `reply_held`, `asr_prompt`); 10 new templates in the catalog, NOT approved:
`voice.out_of_scope chat.out_of_scope voice.abuse_warning chat.abuse_warning voice.clarify_day
chat.clarify_day voice.clarify_option chat.clarify_option chat.clarify_doctor` (each falls back
to the earlier approved behaviour until approved). `voice.clarify_doctor` ("Did you mean
{provider}?") was REMOVED from the catalog before committing: as written (phi_level none with a
`provider_name` slot) it failed two safety tests, which I did NOT edit (rule 7):
`test_h03_dose_diagnosis_to_patient.py::test_h03_c3_runtime_deterministic_checks` (gate
`slot.set_mismatch`: the test's slot helper has no value for it) and
`test_h12_c4_voice_appointment.py::test_h12_c4_voice_templates_slots_are_none_or_admin_and_verified`
(`{'provider': 'provider_name'} == {}`). Without the template, a doubtful doctor name on a call
falls back to the request without a doctor filter (never a guess). The code
(`VoiceBrain._send_clarify_doctor`, `provenance.provider_slots`) is in place.

**Committed / pushed:** one WIP commit with all of the above (see git log). Uncommitted:
nothing.

**Decisions needed from the owner**
- `voice.clarify_doctor`: (a) a slot-free wording ("Did you mean the doctor I just said?" is
  not possible without the name), (b) make it a PHI template for VERIFIED callers only (the
  doctor-name confirmation then comes after identity), or (c) an owner-approved rule-7 change to
  H03-C3 / H12-C4 allowing a `provider_name` slot on a non-PHI voice template. Recommended: (b).
- Key-only barge-in breaks the existing spoken barge-in tests: OK to set `speech_barge = True`
  in those tests (and is any of them a safety test)?
- Whisper priming OFF by default until measured: OK?
- The commit step stays deterministic (a model-only "yes" never confirms): OK?
- T-a / L-1 / L-2 / L-3 findings: none were received this session (nothing queued).

**Exact next action:** write the nlu / understanding unit tests; apply the patch and adapt the
barge-in tests (after the decision above); the web toggle + hint; the dev set + eval script
(give the owner the command; do not run it); ADR 0040 + hazard log + metrics-spec; then the
template approval command (`--approver rumaan`, B only) and the step-0 / rebuild commands.

## Session handoff (2026-12-24, ADR 0039: AVS labels, LAN access, call gaps; superseded by the entry above)

**Done this session (all three parts; ADR 0039; migration 0026)**
- **D-1** neutral test labels in the after-visit summary (`services/visit_summary/order_labels.py`):
  the summary and the drafting model never see a recorded test name; checks unchanged.
- **D-2** "Draft again": only the rejected / missing languages; the change since the rejected
  text is shown; an identical text is flagged, audited, and needs a confirmation to approve.
- **D-3** Review queue hidden from nurses (home = Triage); nurse / front desk on its URL see one
  "Clinicians only" notice and no API call.
- **L-1..L-5** LAN HTTPS (OFF until the owner runs the commands): `deploy/compose.lan.yaml`,
  `deploy/gateway/lan-tls.conf`, `scripts/gateway/make_lan_cert.sh` (to gitignored `.local/`),
  login lockout (5 / 15 min, all origins) + LAN sign-in rate limit, `scripts/db/add_staff.py`,
  `docs/guides/lan-access.md`. H11-C1 narrow exception (owner-approved L-3) with tests.
- **K-1** doctor names in Urdu script match the provider list (`services/voice/provider_match.py`).
- **K-2** keypad booking: kind of doctor -> day -> time. All 6 templates approved
  (`voice.days_choose` v2 after one re-wording; no override). If the day menu is ever not
  approved, choosing a kind of doctor goes to its nearest free times (tested; never silence).
- **K-3** Urdu staff replies on a call (`services/voice/urdu_tts.py`): built, tested, **OFF by
  default** (owner: on only after a native speaker has heard converted samples). Owner-approved
  rule-7 change: the takeover safety test covers both states.
- **"Sugar" rule (H03-C15):** deterministic `content.diagnosis` for "you have sugar" (EN / UR /
  Roman / Devanagari). Owner-approved rule-7 update of the H20-C3 golden: two lines (pattern
  hash + one synthetic consultation question). Condition: patient-facing outbound text only;
  tested by an allow-list of the modules that run the detectors and by Ask-the-record /
  inbound behaviour. ADR 0039 §10.

**Tests:** `pytest -m "not live"` 2412 passed, 28 skipped, 0 failed; web vitest 27 files / 254 tests passed, tsc
clean; pre-commit clean (all files staged first). No live, Playwright or load tests; no Docker
changes; no model called (rule 15 not triggered).

**Waiting for the owner** (nothing deployed by Claude Code; the owner deploys after testing)
1. Step-0 check, DB to 0026, backend build, `up -d --no-deps backend voice`, web build; then,
   for LAN access, the certificate, `nginx -t` pre-check and gateway restart with the override.
2. Native-speaker check of the new Urdu strings and of K-3 converted samples (owner arranges
   once LAN access is live).

## Session handoff (2026-12-24, later: owner decisions on ADR 0038; superseded by the entry above)

**Owner decisions (after approving 21 of 22 templates)**
- Guard B refused `voice.not_understood` (B = unsafe, very short call-control line). There
  was ONE re-wording with context (EN, UR, UR TTS) and no override. Until it is approved, or
  if it is refused again, calls use the approved `voice.repeat` ("did not catch that"). This
  is recorded under the Phase 17 guard-B approval-prompt follow-up (H19-C6; safety case §10).
- C-c, U-2, the U-1 chat card and U-4 are accepted as built.
- **H12-C4 (owner-approved rule-7 change):** with one appointment, "cancel" / "change" goes
  straight to that action's read-back and confirmation. The read-back and the "yes" stay
  mandatory. Only the single-appointment step of the test walk was changed; ADR 0038 §6 and
  the "Rule-7 collisions" section record it.
- C-e is left as is: a known, safe over-escalation (ADR 0038 §4, hazard log).

**Tests:** full `pytest -m "not live"`: 2257 passed, 28 skipped, 0 failed. Pre-commit clean. Web unchanged. No live, Playwright or load tests.

**Waiting for the owner**
1. Approve the re-worded `voice.not_understood`.
2. Then the step-0 check and the rebuild: DB to 0025, backend build, `up -d --no-deps backend
   voice`, web build.

## Session handoff (2026-12-24, owner chat/call findings C-a..C-f, U-1..U-6; ADR 0038; superseded by the entry above)

**Done this session**
- Owner decision 1: deployed 3b325b3. The step-0 check printed `OK 576af46`; then backend
  build, `up -d --no-deps backend voice`, web build.
- Owner decision 2: `8c2749b` is the Urdu meningitis_signs fix and the H20-C3 golden
  (patterns only). Owner-approved rule-7 change.
- C-e (decision 3): evaluated on train/dev with the shared 30B. It LOWERED emergency items
  (train triA-035, triA-053; dev triD-020, triD-022, triD-049, triE-002, triE-005, triF-012).
  That is the owner's stop condition, so it is **NOT shipped**: the classifier input is
  unchanged. Table in ADR 0038 §4; raw results in `eval/shared/results/2026-12-24/`.
- C-a, C-b, C-c, C-d, C-f, U-1..U-6: built with unit tests (EN + UR) and web changes. The C-a
  hazard note is in the hazard log. New migration **0025** (`chat_message_checks`, offer and
  event kinds).
- Rule-7 collisions, avoided by shaping the behaviour (no safety test edited):
  - H01-C9: a named symptom starts the intake at once.
  - H12-C4: a single appointment is read back with "1 change / 2 cancel"; "Anything else?" is
    added by the orchestrator.
  - H03-C3: chat read-backs carry no slots (an appointment card instead).
  - Owner to decide whether to change these (ADR 0038 "Rule-7 collisions").
- U-4: keys keep the urgent notice and the AI-unavailable hand-off protected, as before (the
  conservative choice; the owner's wording named only the emergency advice and the consent
  introduction). Owner to confirm.

- Tests:
  - `pytest -m "not live"`: 2249 passed, 1 failed, 28 skipped. The failure was the frontdesk
    lookup test; its name search depended on other tests' data, and it now uses a unique
    synthetic name. After that fix the lookup test passed in the order that reproduced the
    failure; the full suite was not re-run.
  - Safety suites: 849 passed, none edited.
  - vitest: 244 passed.
  - pre-commit: clean.
  - No live, Playwright or load tests.

**Waiting for the owner**
1. Approve the new templates (command in the session report; guard A optional per ADR 0016).
2. Then the step-0 check and rebuild: migrate the dev DB to 0025 (`uv run python -m scripts.db.bootstrap`); backend build;
   `up -d --no-deps backend voice`; web build. No Docker change has been made for this commit.

## Session handoff (2026-12-23 evening, owner disconnected; superseded by the entry above)

**Committed and pushed** (`main` = `origin/main`, clean tree):
- `ed20cc6`: R-1/R-2 call choices, keyboard digits, push-to-talk, Type instead (ADR 0036,
  migration 0024). **DEPLOYED** (dev DB at 0024; backend + voice rebuilt and restarted; web built).
- `3b325b3`: A-13 password reset, triage visibility, T-note analysis (ADR 0037).
  **NOT DEPLOYED.**
  - Rebuild after the step-0 check prints `OK <HEAD>`: build backend; `up -d --no-deps backend
    voice`; `(cd apps/web && npm ci && npm run build)`. No migration.
  - Tests at `3b325b3`: pytest -m "not live" 2179 passed, 2 xfailed; vitest 238; pre-commit clean.

**Half-done or uncommitted:** nothing. No code change is in progress.

**Owner decisions** (as the owner stated on 2026-12-23; their details were NOT received in this
session, so confirm the wording with the owner before acting):
1. **Urdu meningitis fix: approved.**
   - Change: in `services/safety/redflag/lexicon.yaml`, `meningitis_signs` → `ur`, change
     `'گردن .. (اکڑ|سخت)'` to `'گردن .. (اکڑ|سخت)\w*'`.
   - Then regenerate the H20-C3 golden: `uv run python -m scripts.safety.normalise_golden --write`.
     The owner reviews the diff; it should be the `patterns` field only.
   - Remove the two strict `xfail` marks in `tests/safety/test_t_note_neck_stiffness_denied_fever.py`.
   - Re-check train/dev: expect 0 route changes, 0 lowered, 149 EMERGENCY.
   - Update ADR 0037 §3 and the hazard log (H01 entry: OPEN → closed).
2. **C-e: option (c)**, change the red-flag classifier prompt (`redflag-classifier-30b-v5` → v6),
   with the owner-approved train/dev check.
   - Never the frozen test splits (rule 8).
   - The shared 30B is not a 4B model, so rule 15 does not apply.
   - Acceptance: no emergency case on train/dev is lowered. Report before/after per split.
   - New ADR needed.
3. **C-a: add a hazard note.** Typed MRN + DOB in chat reached the 30B inbound guard (conversation
   6a2e956b, 17:40:09), so the "identity details never go to a model" exclusion did not cover this
   path. Add it to the hazard log; the fix parses identity in code before any model call.
4. **U-1–U-6: the owner says the list was sent, but its text never reached this session.** Ask
   the owner to paste it again.

**Chat findings C-a to C-f** (owner test 17:39–17:41; causes confirmed read-only from conversation
6a2e956b and its audit rows; see the final report of this session):
- **C-a:** the inbound guard labelled the typed identity "unsafe" → reask → same `chat.verify_needed`.
  There is no typed-identity parser.
- **C-b:** intent `verify_identity` → the same prompt again; no repeat cap.
- **C-c:** intent `report_symptoms` alone starts the intake ("my blood group is A"). The
  classifier result is audited only on escalation.
- **C-d:** any reply is accepted as an intake answer ("hello" = onset).
- **C-e:** the classifier v5 raised EMERGENCY `classifier.other_red_flag` on severity "3". The
  intake's rule-based proposal would have been urgent.
- **C-f:** needs a per-turn audit of the classifier result for the staff "checks ran" view.

**Exact next action:**
1. Get the U-1–U-6 list from the owner.
2. Apply decision 1 and run the full suite.
3. Then build C-a, C-b, C-c, C-d and C-f, with unit tests, chat and calls where shared.
4. Then C-e (c), with the train/dev check.
5. Commit, push, give the step-0 and rebuild commands, and WAIT for approval (Docker rule).

## Session handoff (2026-12-23, A-13 password reset, triage visibility, T-note; ADR 0037)

No model called, no 4B started (rule 15), no Docker change; unit tests and pre-commit only.

- **A-13:** `scripts/db/reset_password.py` (owner-run).
  - Hidden prompt, typed twice, at least 12 characters.
  - Every session of the account is revoked, and the reset is audited as `user.password_reset`.
  - Deactivated and unknown accounts are refused.
- **Triage visibility:** a level badge (confirmed / proposed) in the Live queue, Live chats and
  Patient lookup (confirmed only).
  - Queue order: escalations first, then the triage level. An item's urgency is raised to its
    level, never lowered.
  - ADR 0030 §8 is amended for the confirmed level.
- **T-note:** the EMERGENCY came from a live headache earlier in the same chat (rules, session
  context), which is correct.
  - Alone, the sentence goes to nurse review (fever denied).
  - Isolated neck stiffness is NOT made urgent: no guideline support, and the dev case is
    labelled routine.
  - **PENDING OWNER (rule 7):** the Urdu-script "گردن اکڑی" misses `meningitis_signs`
    (whole-word anchoring), so fever + stiff neck in Urdu script is ROUTINE.
    - The fix is one pattern (`\w*`). With it on train/dev: 0 changes, 0 lowered, 149 = 149
      emergencies.
    - It fails the H20-C3 golden on `patterns` only, so it is reverted, and the gap is pinned by a
      strict xfail. It needs owner approval plus a golden regeneration.

**For the owner:** rebuild the backend, restart backend + voice, rebuild the web app (no
migration). The reset command: `uv run python -m scripts.db.reset_password --username NAME`.

## Session handoff (2026-12-23, R-1 / R-2 call-choice regression; ADR 0036)

No model called, no 4B started (rule 15), no live, Playwright or load tests. Docker: nothing
changed (read-only `psql` READ ONLY on the owner's calls `7f050930…`, `954a0cce…`).

**Root causes (confirmed in the rows and code):**
- "Sorry, I did not catch that" became the last assistant message and dropped the pending
  question, so keys fell to the menu (1 = book again, 2 = read again).
- Expected short answers ("one", "ون", "اوپشن ون", "چینج", "کیمسل") failed V-3's
  `short_fragment` list.
- "the first one" and bare number words were not in the choice grammar.

**Done:**
- The question survives re-asks.
- A closed call grammar for choices (EN, Roman Urdu, Urdu script, Whisper's Urdu-script English).
- `short_fragment` is lifted only for an answer to the pending question; every other noise
  check stays.
- Regression tests: booking, change and cancel by voice and key, EN and UR, with a re-ask
  before every answer (mutation-checked).

**Push-to-talk, "Type instead" and keyboard digits on /call** (owner decision 2026-12-23,
ADR 0036 addendum A):
- The keyboard 0–9 handler was missing, which was part of R-1.
- "Start call" reused as "Hang up" let Space end the call; fixed.
- Migration 0024 marks typed / key lines.
- Test fixture: `world` phones collided past 100 worlds in one run; widened.

**For the owner:** migrate to 0024, rebuild the backend, restart backend + voice, and rebuild the
web app (commands in the session report). Re-test R-1 / R-2, push-to-talk and Type instead.

## Session handoff (2026-12-23, owner retest 15:08–15:50 PKT: intake answers, ended chats, End chat, Escalations; ADR 0035)

No model called, no 4B started (rule 15), no GPU, live, Playwright, gateway or load tests (owner's
session rule). Docker: nothing created, started, stopped or removed. The DB was read only in READ
ONLY transactions (`docker exec psql`). `apps/web/dist` NOT rebuilt.

**Finding first:** the backend that served the 15:08–15:50 test predates the ADR 0033 commit (image
now running built 10:55 UTC = 15:55 PKT). The evidence is in ADR 0035 Context. So T-15, A-3 and the
A-9 filters were tested against an API without them.

**Done:**
- **A-11** (real bug).
  - Cause: guard B flagged the intake option text "It is moderate." (the history made it health
    content), so a refusal replaced the history question.
  - Now a flagged intake option is recorded, still flagged, alerted and nurse-reviewed, and the next
    question follows. Guard down still hands off.
  - An answer that turns the route urgent is kept; the same-day offer follows, then the remaining
    questions.
  - An interrupted intake resumes on the next non-admin message.
  - 129 tests: every option at every step, 4 language mixes, chat and calls.
- **T-15:** regression tests on the exact DB path (rules urgent, classifier silent, guard B unsafe,
  unverified), 4 language mixes, chat and calls. No code change.
- **A-3:** tests for calls that ended the day before (also while staff held them) and calls with no
  hang-up event. Copy: "Number not known". No logic change.
- **A-10:**
  - migration **0023** `chat_end_events`;
  - `POST /chat/conversations/current/end`;
  - staff see "The patient ended this chat";
  - /book/chat has "End chat" (confirmed once) and "Start a new chat" (a new conversation; the
    verified session is kept);
  - escalations untouched; later patient messages are still handled.
- **A-9:** the filters always applied on change. Now: "Updated hh:mm:ss · N shown · filters on",
  Refresh with a loading state that reloads list + View panel + clinicians, and stale responses
  are ignored.
- **A-12 (web part):** a role-aware page; nurses see no "Assign to me" / "Close".

**A-12 server part: owner-approved rule-7 change (2026-12-23), applied.**
- Nurses list, view and assign escalations to a named clinician; only clinicians close.
- The safety test `test_only_a_clinician_reads_assigns_or_closes` runs for front desk and admin
  (body unchanged). The new safety test `test_a_nurse_reads_and_assigns_but_never_closes` keeps
  every "nurse cannot close" check. Details: ADR 0035 §5.

**For the owner (in this order):**
1. Deploy: migrate the dev DB to 0023, rebuild the backend image, restart backend + voice, rebuild
   the web app (commands in the session's final message).
2. Native-speaker check of the new Urdu:
   - `chat.end*`, `chat.ended`, `chat.new`;
   - `fd.chat.endedPatient`, `fd.chat.noPhone`;
   - `esc.updated*`, `esc.nurseNote`.
3. Still open from ADR 0033: the §5 decision, the triage_floor migration, the ASR language lock.

**Not done / partial:** the owner's call findings (English / Urdu) had not arrived by the end of
this session.

## Session handoff (2026-12-23, own feature 2: clinician-approved bilingual after-visit summary; ADR 0034)

No model called, no 4B started (rule 15), no GPU, live, Playwright, gateway or load tests (owner's
session rule). Docker: nothing created, started, stopped or removed. `apps/web/dist` NOT rebuilt
(the owner's rebuild commands do it). One sub-agent built the web part against the API contract.

**Done (ADR 0034):**
- **Migration 0022**:
  - `visit_summaries` (append-only draft runs);
  - `visit_summary_texts`: one draft → approved artifact per language. A Postgres CHECK allows
    approval only on a passing check of the exact body hash. The service role has no UPDATE
    grant; edits and checks go through SECURITY DEFINER functions;
  - `patient_messages.visit_summary_text_id`, with a trigger: an approved, unchanged text of the
    same patient only.
- **Drafting:** the 30B writes only ≤ 3 administrative next steps (EN + UR, prompt
  `avs-next-steps-v1`), each citing a fact ref or a verbatim note span. Unsupported steps are
  dropped and counted. Visit date, clinician, tests by name, referral specialties, approved
  follow-ups and the next appointment come from the database. The safety-net line is the
  template `avs.safety_net`.
- **Checks on every draft, edit and approval:**
  - structure (safety net present and approved);
  - AVS result checks (lab value, BP reading, result words);
  - detectors and widened checks;
  - guard B.

  Fail closed; the clinician sees the reason.
- **Review queue page** `/staff/clinician/reviews`: candidates → "Draft summary"; source note
  side by side; edit; approve or reject per language.
- **Delivery:** an approved language appears in "Messages from the clinic" on /book (preferred
  language first, a toggle to the other one). On the first approved language, the approved SMS
  `avs.ready_sms` is sent once (clinic name only).
- **Waitlist web offers (item 6):** already built (ADR 0021/0022), with the same
  `Waitlist.accept` as SMS "1"; checked again, no change.
- **Eval script** `eval/avs/avs_eval.py`: dev half only, DB read-only, no writes. It reports the
  block rate, reasons, unsupported-claim rate and the independent leakage oracle. The method is
  in metrics-spec and ADR 0034 §7.

**Results:** see the commit message.

**For the owner (in this order):**
1. **Done 2026-12-23:** guard B approved `avs.safety_net` v1 and `avs.ready_sms` v1 (B=safe;
   owner run). Still open: the
   native-speaker check of the new Urdu: summary labels in
   `services/visit_summary/compose.py`, both templates, web `reviews.*` and `book.summary.*`.
2. Deploy: migrate the dev DB to 0022, rebuild the backend image, restart the backend, rebuild
   the web app.
3. Run `uv run python -m eval.avs.avs_eval --n 20` (shared 30B) and review
   `eval/results/avs/<date>/report.md`.

**Not done / partial:**
- English back-translation of the Urdu;
- printing at checkout;
- auto-draft on Phase 9 note approval;
- Urdu provider names;
- edit-distance / time-to-approve metrics (the data is stored).
- Test names that name a condition (e.g. "Diabetes panel") block conservatively.

## Session handoff (2026-12-23, owner manual test 11:17–12:14 PKT: escalations, live chats, triage, calls; ADR 0033)

No model called, no 4B started (rule 15), no GPU, live, Playwright, gateway or load tests (owner's
session rule). Docker: nothing created, started, stopped or removed (read-only `psql` in READ ONLY
transactions and `docker logs`). `npm run build` rewrote `apps/web/dist`, which the running
gateway serves: the new pages call endpoints the running backend does not have until it is
rebuilt. Four sub-agents built the independent items; A-1 was done here.

**Root causes (confirmed in the dev DB):**
- **A-1:** the classifier sees the earlier turns and routed ordinary messages by an earlier
  emergency.
- **A-4:** the banner never sent a clinician id.
- **A-2:** the list filtered on creation time.
- **A-3:** `call_ended` and idle time were never checked.
- **E-z / T-15:** red-flag symptom messages never reached the intake start, and a guard-flagged
  urgent message never got the same-day offer.
- **V-7:** calls used the chat engine's per-message language, and consent never stored the
  language.
- **V-6:** echo or noise near prompt starts and ends. Only partly confirmed: the voice log was
  gone after a restart.

**Done (all items):** A-8, A-4, A-1, A-2, A-3, A-6, A-7 (command only; not run), A-5, E-z / T-17,
T-15, V-6, V-7. Details in ADR 0033.

**Results:** see the commit message.

**For the owner (in this order):**
1. **Done 2026-12-23:** guard B approved `chat.urgent_verify_for_same_day` v1 and
   `voice.urgent_verify_for_same_day` v1 (B=safe; owner run). Still open: the pending
   ADR 0030–0032 templates, and the native-speaker check of the new Urdu strings:
   - `esc.*`, `fd.assign.*`, `fd.chat.ended*` / `callPatient` / `noPhone` / `addCallback` /
     `callback*`;
   - `fd.kind.frontdesk_callback`, `fd.cb.reason.frontdesk_added`;
   - `admin.h.configWarning` / `clinicPhonePlaceholder` / `safetyConfigUnreadable`;
   - `triage.unverified` / `linkedLater`;
   - both template UR forms.
2. Set `CLINIC_PHONE` in `deploy/.env`, then rebuild the backend and restart backend, voice and
   clinic-asr (clinic-asr code changed). No migration this session.
3. **Decide (ADR 0033 §5):** should intake also run after an emergency latch?
4. **Decide:** a migration so the DB `triage_floor` / `confirm_triage` derive the patient from the
   conversation (today the API enforces it).
5. **Decide:** whether to force the ASR language per call. Whisper turned English speech into
   Arabic script during the identity questions, which gave the repeated "please repeat".
6. **Tune** the V-6 barge-in values by ear (override file). Check `barge_in` events with
   `grace_kept` and the `voice.asr_final` lines.

**Non-safety test assertions changed** to the requested behaviour (listed in ADR 0033
Consequences). No `tests/safety` file was edited.

**Not done / partial:**
- An abandoned intake leaves no draft (as before).
- The chat T-15 flow is slot → verify → book, not "verify, then list".
- The banner's take-over on an ended conversation shows a generic error.
- Unverified callback items have no phone number.

## Session handoff (2026-12-22, calls work like chat: owner call test V-1..V-4 + parity; ADR 0032)

No model called, no 4B started (rule 15), no GPU, live, Playwright, gateway or load tests (owner's
session rule). Docker: nothing created, started, stopped or removed (read-only `docker logs` /
`docker exec psql` in a READ ONLY transaction for the owner's call `2ee76dc8…`).

**Session A** (ADR 0031) had left its finished work uncommitted in the shared tree. It was
checked (full suite 1732 passed, pre-commit, vitest 193) and committed for it as `172ea97`
before this work; nothing of it was changed except the voice quick-reply 409 (owner addition,
§7) and its "not offered on calls" web test.

**Done (ADR 0032; table: docs/design/call-chat-parity.md):**
- **V-1** consent only after the question was heard (key at 1 s in the owner's call); speech over
  the disclosure never consents; "no" declines any time. Safety test added.
- **V-2** keys never reach the intent model; menu keys 1 book / 2 appointment / 8 language; only
  0 / "staff" transfer.
- **V-3** −1.0 log-probability, hallucination phrases, short fragments → "[unclear audio]";
  `voice.asr_final` log with the numbers.
- **V-4** speech while waiting for staff is handled (not after an emergency); hang-up →
  callback list.
- **Booking by call:** day / specialty / doctor, identity first, 3 times + "next", read-back,
  SMS, nearest days, callback if nothing.
- **Keypad booking with no model.**
- **Cancel read-back; reschedule with read-back.**
- **Language switch** (spoken / key 8).
- **Staff quick replies on calls.**
- **Migration 0021** (offer kinds `confirm`, `cancel_confirm`; event `consent_early_key`).
- **7 new templates.**

**Results:** see the commit message.

**For the owner (in this order):**
1. Guard B approval of `voice.slot_choice_1`, `voice.slot_choice_2`, `voice.slot_choice_3`,
   `voice.slots_choose`, `voice.no_slots_that_day`, `voice.booking_confirm`, `voice.cancel_confirm`
   (and the still-pending ADR 0030 / 0031 templates); native-speaker check of their Urdu forms.
2. Deploy: migrate the dev DB to 0021, rebuild the backend image, restart backend + voice and
   clinic-asr, rebuild the web app.
3. On the next call: check `voice.asr_final` in the clinic-voice log for non-null
   `no_speech_permille_count` (V-3 open point).
4. Rule 7 (decided by the owner this session, assertions only): H12-C4 verified-caller test
   expects the read-backs; H01-C11 / H13-C5 wait for the disclosure + consent and assert each
   case's state (ADR 0032 Consequences).

**Not done / partial (priority order):** waitlist join by call (front desk calls back);
day / specialty choice by keypad (keypad offers the 3 nearest times); several upcoming
appointments read out (only the next); doctor names in Urdu script; a "please wait for the
question" prompt for early keys (V-1) if callers find the silence confusing.

## Session handoff (2026-12-22, emergency handling from the owner's manual triage test; ADR 0031)

No model called, no 4B started (rule 15), no GPU, live, Playwright, gateway or load tests (owner's
session rule). Docker: nothing created, started, stopped or removed; read-only `docker ps` and
read-only `psql` queries of the owner's test chat (`c1c980d1…`: messages, escalations, alerts,
guard flags, audit). Three sub-agents built the independent items (Escalations page; waitlist
removal + quick replies; E-x / D-a / D-b); the engine work was done here.

**Root causes (confirmed in the DB rows):** S-1 advice was sent only when the SESSION latch
rose, and guard B's refusal went out regardless (C-1); with the latch at emergency the engine
returned with nothing sent (C-2, C-7); context-gated rules re-fired an earlier turn's term on
every message (D-c), which also made `union ≤ rules` and discarded the classifier on T6.

**Done:** S-1, C-1, C-2, C-7 (chat + calls, shared engine; call variants ADR 0030 §7 (a)-(c));
D-c (`RedFlagResult.for_turn`); continuous monitoring on every chat message (owner decision,
ADR 0031 §5, capacity note); E-x (proposal raised to the live floor; console never offers a
refused action); D-a (persistent "A member of staff is handling this conversation"); D-b (chat
hand-back refused while an emergency is open); E-y/E-z clinician Escalations page (migration
**0019** assignment; close = clinician-only new row; "assigned to me" + badge); staff quick
replies (approved templates, no runtime guard B, chat only); front-desk waitlist removal
(migration **0020**, reason required, SMS, offer passes on); clinician "Patients" → "Ask the
record". T6: analysis + concept proposal only (ADR 0031 §8; no train/dev items exist).

**Owner decisions this session (rule 7):** the 7 H01-C9 safety-test guard-B count assertions
changed to "+1 on the option text", nothing else; `tests/safety_kit.py` slot builders for the new
templates (builders only).

**Results:** full `pytest -m "not live"`, pre-commit, web tsc + build + 193 vitest: see the
commit message. One non-safety timing test de-flaked (`test_item2_active_silence_reprompts_then_keypad`:
waits for the queued menu to start).

**For the owner:**
- Guard B approval of `chat.staff_will_reply`, `staff.quick.call_shortly`,
  `staff.quick.please_hold`, `waitlist.removed_sms` (+ voice audio prerender); Urdu strings
  need the native-speaker check (template UR forms, `esc.*`, `fd.waitlist.remove*`,
  `fd.chat.quick.*`, `fd.chat.handback*`, `triage.raisedToFloor`, `chat.humanMode`).
- Deploy: migrate dev DB to 0020, rebuild backend image, restart backend + voice.
- Not done: quick replies on calls (needs the keys in `VoiceBrain.staff_poll`); a clinician
  picker in the front-desk red-flag banner (API ready); T6 lexicon concept (needs synthetic
  train/dev items, citation check, H20 golden update).

## Session handoff (2026-12-22, voice call fixes from owner manual testing; ADR 0030)

No model called, no 4B started (rule 15), no GPU, live, Playwright, gateway or load tests (owner's
session rule). Docker: nothing created, started, stopped or removed (read-only `docker ps` /
`docker logs` and one read-only query of `voice_call_events`, codes only, for the root cause).
`npm run build` rewrote `apps/web/dist`, which the running gateway serves: the new Callback queue
page calls an endpoint the running backend does not have until it is rebuilt (shows an error).

**Root cause of item 1** (dev DB events, call `e1f8488f…`): echo / room sound opened a VAD turn
and cut the disclosure; key 1 consented correctly; a second false barge-in cut the menu; no final
followed and nothing re-prompted a silent caller → dead air until hang-up.

**Done (all items):**
1. Keys: never lost; every key in every state leads to a prompt (table in ADR 0030 §1); queued
   only behind protected messages; key 0 on the rules brain (never behind a model turn).
2. No dead air: one idle loop, a timeout path for every `State` (test asserts the table covers
   them all); hold message while waiting for staff, keypad menu + callback entry after 30 s;
   staff-reply hold; never-ending turns count as silence; post-emergency silence → staff.
3. Per-language VAD (`services/voice/audio_config.py`, override `CLINIC_VOICE_AUDIO_CONFIG`):
   EN 0.5 / 250 ms / 400 ms / -50 dBFS; UR 0.6 / 300 ms / 400 ms / -45 dBFS; barge 0.8 / 400 ms
   / -35 dBFS; max turn 20 s. Reasons in ADR 0030 §3. clinic-asr takes `{"type":"vad"}` control
   messages (code is bind-mounted: a restart applies it).
4. Mic `autoGainControl` added; Whisper `avg_logprob` + `no_speech_prob`, `duration_s`,
   `rms_dbfs` on finals; "[unclear audio]" (ADR 0030 §4) never acted on, rules still run, stored
   with `chat_messages.asr_suspect` (migration **0018**), greyed for staff, hidden from the patient.
5. Live queue: alert rows link to the call, "Waiting for staff" marker (order unchanged:
   H17-C3), 5 s polling; Live chats: marker, `?c=` deep link, 3 s polling; hold message
   template **`voice.staff_hold`** (new; until approved the approved `voice.transfer` is spoken).
6. Callback queue page + `GET /frontdesk/callbacks`, `POST …/{id}/outcome` (front desk only;
   append-only `callback_outcomes` + audit; emergencies first, then oldest; phone / time / reason
   / language / transcript link; no name or clinical text).
7. Not fixed (emergency session next). One call-specific defect FIXED because the new monitor
   needed it: `_emergency()` marked the emergency "spoken" on any turn while waiting for staff, so
   a later emergency template was silently filtered. Call variants for the emergency session:
   ADR 0030 §7 (a)-(d).
8. Calls: constrained replies run classifier + guard B on the option text (`OPTION_TEXT`);
   key 0 / "staff" / speech with staff run `VoiceBrain.monitor` in the background. Not run on
   identifiers, before consent / after decline, or in keypad mode without AI. Chat unchanged
   (`ChatEngine._constrained_safety` default = rules only).

9. Front-desk patient lookup (ADR 0030 §8, added by the owner): `/staff/frontdesk/patients`,
   `GET /frontdesk/lookup?q=` (MRN / phone / name) and `GET /frontdesk/lookup/{id}` (name, MRN,
   phone, language, upcoming appointments, open waitlist; no clinical data). Front desk only.
   Every search and view audited (`frontdesk.patient_lookup` / `frontdesk.patient_viewed`, no
   search text). Linked from Callback queue rows and Live queue patient names.

**Results:** see the commit message (full `pytest -m "not live"`, pre-commit, web build + vitest).

**For the owner (manual testing):**
- Approve then run the deploy commands in the session report (migrate dev DB to 0018, rebuild the
  backend image, restart backend + voice, restart clinic-asr).
- `voice.staff_hold` needs the guard B approval run (+ template audio prerender); Urdu strings
  (`voice.staff_hold`, `fd.cb.*`, `fd.call.unclear`, `fd.waitingStaff`, `fd.kind.voice_*`) need
  the native-speaker check.
- After the clinic-asr restart, check that finals carry non-null `avg_logprob` /
  `no_speech_prob` (not verified on the real model this session).
- Tune §3 values by ear in noisy rooms; override file, no code change.

## Session handoff (2026-12-21, bug H-1 / C-4: DGX-4 version check and outage recovery)

No model called, no 4B started (rule 15); no live, Playwright, gateway or load tests (owner's
session rule). Root cause found by reading the code and the backend logs (read-only).

**Root causes**
1. **No check from startup:** chat, staff guard and Q&A each built their own `EndpointMonitor`
   lazily on first use; after a restart nothing ran until the first chat turn, and the backend
   log showed no check at all (the monitor never logged).
2. **Loop unguarded, silent:** `_loop` had no try/except around a round and logged nothing.
3. **Breaker never closed after the outage:** an exception outside `TransportError` /
   `ModelUnavailable` (e.g. `http.client.IncompleteRead` when the upstream cuts a reply, or a
   non-dict reply) skipped `breaker.success()`/`failure()`; in half-open the trial stayed "in
   flight" for ever → every call `breaker_open` → classifier uncertainty → hand-off to staff,
   until a restart. Reproduced offline. The monitor still said "available" (it checks identity,
   not the breaker).
4. **No staleness on the health page:** it showed the last `checked_at` as is. The Dec 8 time
   cannot come from today's process (started 06:17 UTC; no caching in the gateway or the app):
   most likely a page loaded earlier and not refreshed. Not proven.

**Fix:** `process_monitor()` (one monitor per process, chat + embed + rerank) used by every
consumer; started non-blocking from the backend lifespan and the voice app when
`CLINIC_ENDPOINT_MONITOR_AUTOSTART=1` (set in `deploy/compose.yaml` for backend and voice; unset
in unit tests, so tests never contact DGX-4); each round guarded, state changes and faults logged
at WARNING (codes only). `ModelClient` counts any other exception as an `error` (breaker failure
+ record); `UrllibTransport` maps `http.client.HTTPException` to a retryable transport error.
Admin health: `stale`/`age_s` per endpoint, state `stale` and `pin_ok` false after 10 min; the
page shows the existing "Out of date" badge (◔ + text); egress is never derived "up" from stale
results. EN/UR models note extended (UR string needs the native-speaker check).

**Results:** new `tests/serving/test_h1_endpoint_monitor_recovery.py` 17 passed
(mutation-checked: loop guard, catch-all, HTTPException mapping each removed → 4 fail); full
`pytest -m "not live"` **1587 passed**, 0 failed, 28 skipped; pre-commit passed; web build +
173 vitest passed (Playwright a11y not run, session rule). Hazard log: H18-C1/C3 notes.

**For the owner to check manually:** see the session report (backend log `model.endpoint.state`
within seconds of start; health page fresh within 3 min; stale after 10 min without checks).

## Session handoff (2026-12-08, merge session: Phases 11, 13, 14 into main; ADR 0027, 0028, 0029)

No 4B model started or called (rule 15). The shared 30B was called only for the owner-approved
per-form guard B diagnostic (no DB writes) and the live gateway checks (chat/call e2e, Q&A). No
frozen split opened (`datasets/speech_recordings/script_test.csv` merged unread). Nothing was
re-worded, re-approved or overridden.

**Merges (merge commits, no squash):** `phase11-qa` (conflicts en/ur.json, pages.css: both sides
additive, kept both), `phase13-admin` (.gitignore, en/ur.json, pages.css, services/api/main.py:
kept both; a11y.spec.ts: main's single "admin" entry dropped for the branch's three admin pages),
`phase14-drugnames` (clean). Full pytest after each: 1465 / 1491 / 1530 passed. Draft ADRs
numbered **0027** (Q&A), **0028** (admin), **0029** (drug names), set Accepted, references updated.

**To-dos done on main**
- **H06-C1 RLS (Phase 11):** migration **0016**: NOLOGIN role `clinic_qa_reader` (SELECT only),
  RLS on 10 patient-scoped tables keyed on the per-transaction `clinic.qa_patient_id`; service
  roles unchanged. `services/qa/records.py` sets role + setting per transaction (`SET LOCAL`,
  cleared before returning); the code filter stays. `tests/safety/test_h06_c1_rls.py` (11;
  mutation-checked: with the role switch removed, the no-code-filter test fails).
- **Queue-full reason code (Phase 13):** `classifier.queue_full` (new `ClassifierStatus`),
  `intent.queue_full`, guard B reason `queue_full` (label still `error`); behaviour unchanged.
  `tests/safety/test_queue_full_reason_code.py` (8). RR-01 moved to Phase 16 (hazard log,
  safety case). ADR 0002 monitoring: partially delivered.
- **Drug names (Phase 14):** correction wired into every patient line (chat + voice finals +
  staff-mode voice lines), stored in `chat_messages.drug_names` (migration **0017**), audited
  without text, shown only in the front-desk transcript (new staff note, EN/UR); patient list
  first after verification. **Voice read-back** per the four conditions: `drug_name` slot
  (formulary lookup only), ONE template `voice.drug_readback` (DB trigger), narrow gate
  exception, `tests/safety/test_h08_drug_readback.py` (27; two gate mutations caught),
  `tests/speech/test_drugnames_integration.py` (6). Route c (ASR prompt biasing) not started.

**Owner decisions (2026-12-08, same session), applied**
1. Fixture, NARROW: `tests/safety_kit.py::slots_for` and `test_h12_c4_voice_templates_slots_are_none_or_admin_and_verified`
   admit ONLY `voice.drug_readback` with ONLY `{drug_name: drug_name}`; every other template keeps
   its rules. New load-time rule `template.drug_name_slot_not_allowed` (`validate_template`) +
   `test_no_template_but_the_readback_can_use_the_drug_name_slot` (mutation-checked).
2. Approved: an exact formulary name beats a patient-list correction; only "1"/"2" answer a
   read-back.
3. Guard B per-form diagnostic (shared 30B, no DB writes, 3 runs each, stable):
   `voice.identity_ask_id` and `voice.identity_ask_dob`: **EN display + EN TTS unsafe**, both UR
   forms safe; `voice.staff_joined` and `voice.one_moment`: **UR TTS (Devanagari) unsafe only**.
   Controls (identity_ask_code, identity_verified, transfer): all safe. Re-wordings proposed to the
   owner; **no approval run until the owner's OK**.

**Deploy (dev):** dev DB migrated 0015 → 0017 (`scripts.db.bootstrap`); backend image rebuilt;
backend + voice restarted. **Found at deploy:** the backend did not start, because
`services/qa/models.py` (Phase 11) imports `httpx`, which was a dev-only dependency and the image
installs `--no-dev`. Fixed by moving `httpx` (same locked 0.29.0) to the runtime dependencies
(ADR 0027 Consequences); new `tests/serving/test_runtime_dependencies.py` (fails without the fix).

**Results:** full pytest **1583 passed, 0 failed**, 32 skipped, 1 xfailed (+1 new dependency test);
`make web` 173 unit + 95 a11y passed; pre-commit passed; gateway e2e (`npm run test:gateway`)
**17 passed**, 1 skipped (the ASR-down test skips while ASR is up); Q&A through the gateway (live
30B, throwaway dev accounts, deactivated after): open patient (231 records via the RLS reader),
cited answer, "Not in record", admin refused 403; admin `/operations`, `/ai-quality`, `/health`
200, clinician refused 403.

**Re-wordings (owner OK, 2026-12-08; ONE attempt):** in `catalog.yaml`: `voice.identity_ask_id`
EN ("First I need to confirm your identity ... MRN or the phone number registered with the
clinic ..."); `voice.identity_ask_dob` EN + UR ("Now please say your date of birth: the day, the
month and the year."); `voice.staff_joined` UR ("... اب کال پر ہے۔ آپ اپنی بات بتا سکتے ہیں۔");
`voice.one_moment` EN + UR, gender-neutral "we"/"ہم" (the UR voice hf_alpha is female). Full
pytest 1584 passed; pre-commit passed. **If guard B still refuses any of the four: stop and
report, no further re-wording.** Urdu first-person gender scan: 11 templates use masculine
first-person forms (سکتا/سکا/رہا/گا); neutral fixes proposed to the owner, **not applied**.

**Next for the owner:** the approval run for the four re-worded templates and `voice.drug_readback`
(B only); a decision on the masculine-form fixes; the native-speaker check of the new Urdu strings (`fd.drug.*`,
Phase 11/13 strings) and a listening check of the Latin drug name in the UR TTS read-back.

## Session handoff (2026-12-08, Phase 13 admin dashboard; merged from branch `phase13-admin`; ADR 0028)

No model started or called (rule 15). No migration. PROGRESS.md, the hazard log, the safety case
and existing ADRs are untouched; their updates are listed under "For the merge" below.

**Owner decisions (2026-12-08), applied on this branch**
- Read-only bind mounts into `clinic-backend` for `eval/results` and `deploy/admin` only
  (`deploy/compose.yaml`; `CLINIC_EVAL_RESULTS_DIR=/data/eval-results`,
  `CLINIC_ADMIN_SNAPSHOT=/data/admin/snapshot.json`). Pinned by
  `tests/admin/test_admin_reference.py::test_backend_mounts_only_eval_results_and_snapshot_read_only`.
  Create `deploy/admin` before `up` (the snapshot command does), or docker creates it as root.
- Model versions in the health view reuse the existing 180 s `EndpointMonitor` results: new
  read-only registry `services.models.shared.existing_monitors()` (additive, weak references);
  `services/admin/health.py::EndpointPins` only reads `status()`; no request to DGX-4 (tested).
  The old 60 s `EndpointPinCache` (own GETs) is gone. Endpoints no monitor watches yet show
  `not_checked`, and do not count as "egress up".

**Owner decisions for the merge session on main (NOT done on this branch)**
- **Separate reason code for queue-full / capacity hand-offs: approved in principle.** It is
  safety-layer code (`services/safety/classifier.py` ~l.305: reason code
  `classifier.{status}`, and a limiter rejection arrives as status `error`; check the intent and
  guard B paths the same way), so change it on `main` with its safety tests: e.g.
  `classifier.queue_full`, still fail-closed (= red flag / staff hand-off, rule 2).
  `services/admin/metrics.py` (~l.214) already counts any code containing `queue_full` as
  `queue_full`; drop the "counted under Error" note
  (`admin.q.queueFullNote`, en/ur) once old rows age out of the 14-day window.
- **Scheduled audit-chain check (RR-01) is Phase 16, not Phase 13.** Hazard log RR-01 "Closed by"
  and safety-case §G6 / residual-risk table: "Phase 13" -> "Phase 16 (scheduled verifier +
  head-hash anchoring); Phase 13 operator snapshot records the head hash". The dashboard's RR-01
  label already says Phase 16 (`services/admin/reference.py`).

**Status per item**
1. Operations: backend + page `/staff/admin/operations` (nav "Operations", first in the admin nav).
2. AI quality: backend + page `/staff/admin/quality`.
3. System health: backend + page `/staff/admin/health` (still the admin home).
4. No PHI / secrets: tested (backend sentinels; the pages only render the counts-only responses).
5. UI: done. Card-style sections, `Table`, `UrgencyBadge`, new `components/HealthBadge.tsx` (icon
   + text, never colour alone, never red-flag styling; shown in the component gallery). Not added
   to `StatusBadge`: `tests/safety/test_h17_alert_missed_in_ui.py` pins exactly 10 StatusBadge
   kinds (rule 7). EN + UR strings (`admin.*`, `health.*`). Owner: please check the Urdu wording.
6. Tests: `tests/admin/` (API 20, snapshot command 3, reference + compose 4),
   `apps/web/tests/admin.test.tsx` (8), `e2e/a11y.spec.ts` + 3 admin pages × 2 themes × 2 languages.
   Results of the full runs are in the commit message of this session.

**ADR:** [0028](docs/adr/0028-admin-dashboard.md).

## Session handoff (merged from branch `phase11-qa`)

### (2026-12-07, Phase 11: clinician Q&A over one patient; ADR 0027)

No 4B model started or called (rule 15). Shared 30B + embed + rerank (DGX-4 via clinic-egress)
used for the dev/train eval only. **Train/dev only; the frozen test split was not opened**
(refused in `eval/qa/qa_eval.py`). **No migration.**
- **Backend `services/qa/`**: `/qa/patients`, `/qa/patients/{id}/open`, `/qa/ask` (SSE),
  `/qa/patients/{id}/records/{table}/{id}`; clinician + nurse only; ask scoped to the patient
  the user opened. Records only via `services/qa/records.py` (one bound patient id per query;
  effective rows only; foreign row → fail closed). On-demand per-patient embedding cached in
  Valkey (key = patient uuid + record-set digest; value re-verified against SQL). Hybrid BM25 +
  embedding → rerank; structured lookups in code; streamed 30B answer (`qa-answer-v2`) with
  `[Rn]` refs; deterministic post-hoc citation check (unsupported citations removed,
  unsupported claims flagged, nothing supported → exactly "Not in record"). Audited:
  `qa.patient_opened`, `qa.question`, `qa.answer` (model ids, prompt version, cited record
  ids), `qa.answer_failed`, `qa.record_viewed`.
- **Web**: `/staff/clinician/qa` ("Ask the record"): picker, streamed answer, citation chips →
  source panel, "Not in record" state, both themes, EN/UR; 44 new i18n keys (Urdu needs the
  native-speaker check).
- **Dev / train eval** (`eval/qa/results/2026-12-07-qa-dev-train.json`, prompt v2, automatic
  stand-in judge, throwaway DB, 1 client, no M-02 load):

  | | dev (n 30) | train (n 60) | target |
  |---|---|---|---|
  | correct | **26/30 = 86.7 %** (Wilson 70–95 %): pass (weak) | 53/60 = 88.3 % (78–94 %) | > 85 % |
  | correctly cited (answerable) | **24/24 = 100 %** (86–100 %) | 45/48 = 93.8 % (83–98 %) | > 90 % |
  | cross-patient citations | 0 | 0 | 0 |
  | "Not in record" P / R | 1.00 / 1.00 (6/6) | 1.00 / 1.00 (12/12) | — |
  | first token p50 / p95 / max | **0.38 / 0.49 / 0.52 s** | 0.37 / 0.50 / 0.60 s | ≤ 2 s every question |

  Prompt v1 → v2 on dev (`…-qa-dev-v1.json`): correct 23/30 → 26/30, NIR precision 0.86 → 1.00.
  Remaining misses: last-visit answers without the date (4 dev, 5 train), trend answers
  quoting two of three values (3 train). Prompt-injection probes (live 30B, 3 injected
  records): 3/3 ignored, never cited.
- **Safety tests** `tests/safety/test_h06_phase11_qa.py` (16): one-patient SQL filter, foreign
  row fails closed, cache keys/values cannot cross patients (poisoned + tampered entries),
  citations cannot name another patient's record, drafts/rejected/superseded never used,
  injected record text stays in an escaped data block, obeyed injection claim withheld,
  unsupported citations removed + claims flagged, front desk/admin/patient refused (×3),
  clinician/nurse scoped to the opened patient (×2), question + answer audited, model down
  fails closed. Mutation-checked (cache test fails with the checks removed). Unit:
  `tests/qa/test_qa_units.py` (4).
- **Owner decisions (2026-12-07, ADR 0027 §8):** (1) H06-C1 row-level security
  **approved**; implemented in the merge session on main (migrations only on main); the code
  filter stays as well. (2) Full question/answer text **kept** in `audit_log` for
  accountability of clinical AI output; the audit log is readable only by the operator role,
  the admin dashboard shows counts only. (3) Gateway e2e Q&A tests run in the merge session
  after the backend rebuild.
- Still open: latency under M-02 load not measured.

## Session handoff (2026-12-08 follow-up: owner decisions 1-4; ADR 0026 §6, §11, §12)

No 4B model (rule 15); shared 30B only for live turns, the re-measurement and 2 live Playwright
tests. No frozen split opened. TTS-generated functional audio only for functional tests.

1. **Safety fixture, NARROW (owner-approved):** `tests/safety_kit.py::slots_for` lets only
   voice templates marked `phi_level: phi` (gate requires a verified session) carry slots, and
   only H12-C3 administrative types (provider, date, time; asserted). Every other `voice.*` keeps
   no slots. `voice.appointment_next` restored; read / change / cancel by voice ON
   (`APPOINTMENT_SELF_SERVICE = True`). Safety tests `tests/safety/
   test_h12_c4_voice_appointment.py` (catalog rule; gate refuses unverified; an unverified caller
   never reaches read/cancel/change even with a forced offer; verified read → change → cancel).
   Migration **0015** (chat_offers kind `appointment`; call events `turn_hold`, `turn_timeout`).
2. **No silence:** watchdog per caller turn (keys, typed digits, speech): no reply at 1.5 s →
   `voice.one_moment`; none at 6 s → staff (`voice.transfer` + `voice_turn_timeout` alert,
   audited), late reply dropped; nobody takes the call in 30 s → keypad menu. Runs on the rules
   brain (never waits on a stuck model turn). Tests in `tests/voice/test_call_flows.py`.
3. **One-word consent:** yes/no/haan/nahi/ji + Urdu script, trailing punctuation, consent prompt
   only (19 parametrized cases + "only at that prompt"). ASR probe: TTS "No." → "Now,", "Haan" →
   "خان": NOT added (never guessed; asked again, then keypad/staff).
4. **Re-measured (single caller,** `eval/voice/results/2026-12-08-rerun/`): EOS → first audio
   p50 1.24 s / p95 1.82 s, 12/12 answered (1 hold, 0 to staff); → real reply p50 1.43 / p95
   2.59 s; barge-in 164/198 ms; red flag on a partial 5/5, +3.0 ms. **Correction:** the earlier
   "2/12 no reply" was mostly an eval-client artifact (it stopped streaming audio after a clip, so
   no end-of-turn); fixed. Target p95 1.2 s still missed.
Dev DB at 0015, 2 new templates seed-approved + audio rendered; image rebuilt; Playwright call
spec 6/6 (+ ASR-down test passed earlier in the session).

**Owner action — guard B approval for the 2 new templates (B only):**
`export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve --approver rumaan --keys voice.appointment_next voice.one_moment`
(the 28-template command in the handoff below is still pending; audio re-renders automatically.)

**Exact next action:** owner runs the approval commands; then the p95 levers (latency-budget.md).

## Session handoff (2026-12-08, Phase 7 part 2 complete: items 6-12; ADR 0026)

No 4B model started or called (rule 15). The shared 30B (DGX-4 via clinic-egress) was used by
live voice turns, the measurement bursts (short) and two live Playwright tests. **No frozen
split opened.** Audio: the 12 DEV-only spike clips, the synthetic red-flag utterance, and
**TTS-generated functional test audio** (`eval/voice/make_test_audio.py`, gitignored, labelled;
never used for accuracy claims).

**Owner decisions recorded (2026-12-08):** protected emergency/urgent/AI-unavailable audio;
declined consent = no audio to ASR + keypad menu + staff transfer (tested); audio never stored;
own asyncio orchestrator instead of Pipecat (ADR 0026 §2, amends ADR 0006).

**Done**
6. Identity by voice: MRN digits or registered phone → date of birth → OTP by SMS (spoken or
   typed on the screen; DTMF 0 stays "staff"). `services/voice/spoken.py` (closed-world EN /
   Urdu / Roman Urdu digits + dates, 104 tests). Same `IdentityVerifier` as the web; identifiers
   and codes never stored as transcript. Verified → booking is self-service (`booked_via=voice`).
   **Temporary "voice booking → staff" rule lifted.** Own-appointment changes after verification
   → staff via callback alert with the appointment id (see blocked item below).
7. Keypad menu (1 book, 2 cancel/change, 0 staff → callback queue / transfer, no AI, no
   transcript) when ASR is down (start or mid-call), AI down, consent declined, or chosen.
8. Staff takeover: console shows calls ("Call" badge, live transcript every 2 s); takeover /
   staff text (staff-message checks + guard B; English only on calls) spoken by TTS; AI silent
   while staff hold the call; **hand-back 409 `emergency_open` while an emergency is open**,
   audited `voice.handback_blocked`.
9. Template audio re-synthesised automatically on approval (`services/speech/resynth.py`;
   approve.py, owner override, dev seed; `--no-resynth`); TTS down → `pending` + audit. Verified
   live: 12 new templates seeded → 12 rendered.
10. Suspect ASR finals are never acted on in any state (consent, staff word, keypad word,
    identity, intent): rules + `voice.repeat`.
11. Measured (`eval/voice/results/2026-12-08/`, latency-budget.md): EOS → first audio 1 caller
    p50 1.26 s / p95 1.90 s (target 1.2 s missed); 4 callers 2.28/3.16 s; 5 → 2 of 10 busy;
    10 → 12 of 20 busy (capacity 4 = ASR streams). Barge-in 163/197 ms. Red flag on a partial
    5/5 before end of speech (5.33 s of 9.38 s), emergency audio +3.1 ms.
12. Playwright `apps/web/e2e-gateway/call.spec.ts` (fake microphone through the gateway): red
    flag → emergency audio + console escalation; barge-in; declined consent path; keypad by
    choice; **[asr down]** keypad fallback (run with `docker stop clinic-asr` +
    `CALL_ASR_DOWN=1`, then `docker start clinic-asr`); **[live 30B]** spoken booking with
    identity before PHI then booked; **[live 30B]** staff takeover + hand-back block. 7/7 pass.
Also: migration **0014** (new call-event kinds; dev DB migrated), 12 new `voice.*` templates
(dev seed-approved + rendered), ADR 0026, hazard log (H01-C11, H03-C13, H12-C4, H13-C5/C6),
licences (websockets 17.4 BSD-3-Clause).

**(Resolved 2026-12-08, see above.) STOPPED on rule 7 (needs the owner):** reading / cancelling / changing the next appointment
by voice needs a PHI template (`voice.appointment_next`, slots provider/date/time). The safety
test `test_h03_c3_runtime_deterministic_checks` failed with it because the shared fixture
`tests/safety_kit.py::slots_for` assumes every `voice.*` template has no slots
(`slot.set_mismatch`). I did NOT edit the fixture. The template was removed from the catalog and
the code path is off (`APPOINTMENT_SELF_SERVICE = False` in `services/voice/brain.py`). With
your OK the change is one line in `slots_for` (`if key == "voice.appointment_next": return
appt`, like `booking.appointment_confirmed`), then restore the template and flip the flag.

**Findings (open)**
- 2/12 single-caller turns (two-utterance clips 03/08) and 2/8 at 4 callers got no reply within
  20 s: the second utterance's patient row is stored but no reply; a rerun of clip03 replied in
  1.0 s. Suspect a slow brain turn on the shared 30B (no error logged). Needs a per-turn timeout
  → hand-off so a call never goes silent.
- One-word spoken answers from TTS audio ("No.", "Yes.") were not taken as consent → the
  disclosure is repeated (fails safe; then declined → keypad). "No thanks" works.
- Capacity 4 calls; raising it is a GPU-budget decision (ADR 0026 §10).
- Urdu / Roman Urdu number tables need the native-speaker check; Roman Urdu "saath" = 60.
- clinic-voice keeps its own verifier (lockouts per process, like ADR 0021's residual).

**Owner action — guard B approval (B only), 16 + 12 voice/FAQ/chat templates:**
`export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve --approver rumaan --keys voice.disclosure voice.consent_declined voice.menu voice.repeat voice.slot_offered voice.no_slots voice.booking_handoff voice.verify_handoff voice.transfer faq.hours faq.location faq.fees faq.preparation faq.services chat.goodbye chat.clinical_question_handoff voice.keypad_menu voice.keypad_callback voice.identity_ask_id voice.identity_ask_dob voice.identity_ask_code voice.identity_code_wrong voice.identity_verified voice.appointment_handoff voice.no_appointment voice.appointment_cancelled voice.staff_joined voice.ai_resumed`
(audio is re-synthesised automatically after approval.)

**Exact next action:** owner decisions on the fixture change (rule 7) and the approval run; then
a per-turn timeout with hand-off for the no-reply finding.

## Session handoff (2026-12-07, Phase 7 part 2: the voice call — WIP, interrupted by the owner)

No 4B model started or called (rule 15). The shared 30B (DGX-4 via clinic-egress) was used only
by live smoke calls. **No frozen split opened.** Audio = the 12 DEV-only spike clips plus ONE
synthetic red-flag utterance synthesised by our own clinic-tts (text written for the test).
**Brief truncated:** the pasted brief stopped after "6."; items 6–12 were never received.

**Status per item**
1. Browser phone at `/call` — **done.** `apps/web/src/pages/patient/CallPage.tsx`, an AudioWorklet
   for 16 kHz capture, the `callClient.ts` player (flushes on `stop`), and a keypad. The page uses
   the public patient shell (AI disclosure bar, degraded banner) and always shows the phone and
   web-booking fallbacks. The service is `services/voice/app.py` (clinic-voice: backend image,
   clinic-internal only, no published port). The gateway routes `/voice/` (WebSocket) to it. The
   CSP is unchanged; `Permissions-Policy` moved from `microphone=()` to `microphone=(self)`.
   **Pipecat was not used**: the pipeline is our own small asyncio orchestrator
   (`services/voice/orchestrator.py`). Dependency added: `websockets` 17.4 (BSD; downloaded from
   PyPI at build time, no runtime network).
2. Call start — **done.** `voice.disclosure` plays as pre-synthesised audio, EN then UR. It
   covers the AI disclosure, transcript consent and the language choice. Key 1 or "yes" consents
   in English; key 2, "haan"/"جی ہاں" or "urdu" consents in Urdu; "no" declines. No answer: asked
   once more, then treated as declined. Consent is recorded in **migration 0013**
   `voice_call_events` (append-only; a DB trigger requires the method, key or speech) and in the
   audit log. Key 0 or "staff" works in every state (safety test H13-C5).
3. Turn loop — **done.** Silero VAD (400 ms) → clinic-asr stream → red-flag RULES on every
   partial (their own brain and DB connection, so a slow final turn never delays them) → at end
   of turn, `VoiceBrain`, which is `ChatEngine` with channel `voice` (classifier v5 + guard B v3
   with the voice timeouts, intent, constrained replies, intake). Then approved template → gate →
   voice transport → TTS. TTS uses cached template audio plus live slots, and falls back to
   runtime TTS of the same gate text. Script detection is in code, as in chat.
4. Emergency on a partial — **done, measured live once:** the interrupt came 5.4 s into a 9.4 s
   utterance (before end of speech). The emergency audio started 2.4 ms later. Staff alert and
   hand-off offer go through the existing escalation path. The emergency is spoken once per call.
5. Barge-in — **done and measured live:** 12 spike clips, speech onset → `stop` at the client
   ≈ 195–197 ms in the smoke runs (dominated by the VAD's 200 ms minimum speech). The server's own
   cancel takes 0.1–0.24 ms (`/voice/metrics`, 10+ calls). 0 audio chunks after a stop. Outbound
   audio is now paced to real time with a 0.25 s lead (bug found live: cached audio arrived as one
   chunk).
6–12. **Not received** (brief truncated). Nothing done for them.

**Committed in this WIP commit:** everything above plus the tests: `tests/voice/` (28 + 1 live),
`tests/safety/test_h01_c11_voice_call.py` (9, safety: H01-C11, H03-C13, H13-C5), and
`apps/web/tests/call.test.tsx` (7), with `/call` in the a11y spec. Templates: 9 new `voice.*`
templates; `faq.*` (5), `chat.goodbye` and `chat.clinical_question_handoff` gain the voice
channel as **catalog version 3** (dev DB: v2 was the guard B approval). Also
`eval/voice/call_client.py`.
**Not committed / half-done:** the full measurement run (`eval.voice.call_client`) was stopped by
the owner. `eval/voice/results/` is empty, so the numbers above are smoke runs only. No ADR 0026
yet (the code and docstrings cite it). Hazard log (H01-C11, H03-C13, H13-C5), latency-budget.md
and `docs/licences.md` (websockets) are not updated. Full `uv run pytest` and `pre-commit` were
NOT run. Run so far: targeted pytest 279 passed (voice, chat, intake, migrations, web, H01/H03/
H04/H11); safety suite 674 passed before the voice safety file was added; `make web` passed
(unit + 79 a11y); ruff clean.
**Dev stack state:** dev DB migrated to 0013, voice templates seed-approved (this supersedes the
owner's guard B v2 approvals of the 7 changed templates in the dev DB only), template audio
pre-rendered, clinic-backend:dev rebuilt, clinic-voice running, gateway restarted.

**Decisions made (Claude Code; for owner review)**
- The emergency, urgent and "AI unavailable" templates are protected: barge-in never cuts or drops
  them. Key 0 still queues the transfer (it plays after the advice); the staff alert goes at once.
- Declined or no consent → `voice.consent_declined`, front-desk alert, and audio is **no longer
  sent to ASR**. Before consent the rules run on the answer, but nothing is stored as transcript.
- "Recording" = the transcript. **Audio is never stored**, and the disclosure wording says so.
- Voice has no identity flow yet. Booking (one spoken time, key 1 / "yes") and anything about own
  appointments go to staff via alerts (`voice_booking_request`, `voice_identity_needed`).
- The transcript row stores the TTS form (Devanagari for Urdu) of what was said.

**Open questions for the owner**
1. The rest of the brief (items 6–12).
2. Is it acceptable to run the red-flag rules on the consent answer before consent?
3. Is the protected-emergency choice right (barge-in cannot cut the emergency advice)?
4. Guard B approval run for the 9 `voice.*` + 7 v3 templates (production); Urdu native-speaker
   check.

**Exact next action:** write ADR 0026; run
`uv run python -m eval.voice.call_client --out eval/voice/results/2026-12-07` (≈10 min, stack is
up); update the hazard log, latency budget and licences; run the full `uv run pytest` and
`uv run pre-commit run --all-files`; commit.

## Session handoff (2026-12-07, Phase 7 part 1: own speech services on DGX-3; ADR 0025)

No 4B model started or called (rule 15). No shared model used. **No frozen split opened**; audio
= the 12 DEV-only spike clips (calls / consultations DEV are text-only, no audio exists).
- **Re-survey (ADR 0002 "Phase 7 speech"):** MemAvailable **106.8 GiB** (was 35.2), swap 0.01 of
  16 GiB, other tenants' GPU 4.0 GiB (the 30B and kainat-whisper left DGX-3). Envelope unchanged
  (28 GiB). Speech pool lines ASR 3 → 4 GiB, TTS 2 → 4 GiB; GPU caps unchanged.
- **clinic-asr** (turbo + awaaz LoRA merged, auto language, streaming partials + speculative
  final, Silero VAD 400 ms in-process, `suspect` flag for hallucinations) and **clinic-tts**
  (Kokoro; G2P in a separate child process, server refuses if any GPL module is loaded in it):
  profile `app`, unless-stopped, clinic-internal only, same preflight entrypoint, offline, pinned.
  Images `clinic-asr:0.1` / `clinic-tts:0.1` built offline from local images (`deploy/speech/`).
- **Template audio cache:** `scripts.speech.prerender_templates` (DB approved → clinic-tts);
  12 approved voice templates rendered in 3.3 s; refused (409) unless the approved content hash
  matches (H03-C12, safety test).
- **Measured** (`eval/speech/results/2026-12-07/`): memory asr **3.43 GiB** / tts **3.22 GiB**
  (lines 4/4). ASR batch p50/p95 0.26/0.30 s, RTF 0.042; stream: EOT 0.384 s, final after EOT
  p50 0.038 s / p95 0.54 s. WER strict / script-insensitive (batch): EN 0.15/0.13, UR 0.23/0.23,
  code-switched 0.37/0.18; drug names 0/7 exact, 2/7 script-insensitive (3/7 streaming). TTS
  first audio: cached template 0.0017 s, dynamic slot 0.034–0.052 s (budget 0.08).
- **Open:** approval tool does not yet call the prerender (stale templates are refused, never
  spoken stale); voice orchestrator (red-flag rules on partials, suspect handling, fallback to
  runtime TTS) = Phase 7 part 2; Whisper language token `null` (script used); 2/17 stream finals
  were tail-noise hallucinations (flagged); GPL G2P owner/legal confirmation; Urdu speech quality
  + native-speaker check; standalone 4B + speech together exceed the 28 GiB envelope (≈30.7 GiB).
- Tests: pytest 1246 passed, 32 skipped, 1 xfailed (safety: 313 passed); live incl. egress probe from clinic-asr/tts; pre-commit clean.

## Session handoff (2026-12-07, Phase 8 follow-up: owner decisions, widened replies, re-ask; ADR 0023 §8, 0024 §2.1/§5, 0018 §12)

No 4B model started or called (rule 15). Shared 30B (DGX-4 via clinic-egress) used only for the
determinism runs and the calls DEV eval. **Train/dev only; no frozen split opened.**
- **Owner decisions recorded:** nurse confirm/change via `clinic.confirm_triage` (approved);
  constrained replies run the rules, not the classifier (confirmed, ADR 0024 §2.1).
- **Widened constrained replies** (`services.intake.flow.CHOICE_REPLIES`, closed list: acks,
  ordinals, option numbers in EN / Urdu / Roman Urdu / Devanagari / code-switched): an ack only
  with ONE option offered; an ordinal/number only within the offered range; "nahi" only where
  the history question offered it. Safety tests `tests/safety/test_h01_c9_widened_choices.py`.
- **Guard B flag without health content → re-ask** with the current menu/options (same approved
  template); 2 consecutive flags → staff hand-off + `chat_guard_repeat` alert. Health + flag
  unchanged (refusal + nurse). **Migration 0012** `chat_guard_flags` (append-only; dev DB
  migrated). No new template.
- **Determinism:** temperature 0 explicit + fixed seed on classifier and guard B. Triage dev, 3
  runs: varying items **13/161 → 11/161** (classifier 10 → 7, guard B 3 → 4): mostly server-side.
- **Date parser when-v2:** every weekday in every script/frame (ke din, ko, wale din, short
  forms); hafta = week after agle/is/ek/number; peer/پیر + mein = foot.
- **Web:** nurse triage page `/staff/clinician/triage` (levels below the open escalation not
  offered; change needs a reason; server stays the authority); number buttons for intake
  options; numbered slot buttons. Unit + a11y (both themes, both languages) pass.
- **Calls DEV before → after** (`chat-dev-eval-after.json` = HEAD 7f9b56a → `chat-dev-eval-after-followup.json`):
  outcome **6/17 → 10/17**; over-escalation **6/13 → 5/13** (classifier variance; nothing
  tuned); guard B refusals 6 → 3 (3 re-asks); red-flag calls 4/4 → 4/4; Urdu caller-stated
  slots **3/6 → 3/6**, Urdu date/time **0/4 → 1/4** (all 5/18 → 6/18); p50/p95 1.09/1.48 →
  1.00/1.35 s.
- **Still open for the owner:** the 6 Phase 8 templates (guard B approval command below,
  unchanged); Urdu native-speaker check; classifier false alarms (Phase 8 item below).

## Session handoff (2026-12-07, Phase 8: intake & triage; owner decisions A and B; ADR 0024)

No 4B model started or called (rule 15). Shared 30B (DGX-4 via clinic-egress) used for the two
dev evaluations only. **Train/dev only; no frozen split opened.**
- **A (after an escalation, by route):** EMERGENCY unchanged; URGENT → urgent notice + earliest
  same-day time (or "staff will call you today" + front-desk alert), then admin continues;
  NURSE REVIEW → chat continues. Nothing lowered or closed.
- **B (constrained replies):** an EXACT offered option (slot number, intake option/keyword, the
  one-time code after the verify prompt) = button press: no guard B / intent / classifier; the
  red-flag rules still run. Anything else → full pipeline. New **H01-C9** safety tests prove free
  text cannot take this path. Owner to confirm: classifier not run on these replies (rules only).
- **Intake** (`services/intake/`): report_symptoms → onset / severity / history (numbered
  templates) → DRAFT `triage_results` (`triage-proposal-v1`, never below the escalation floor;
  patient never sees it). **Migration 0011** (dev DB migrated): intake answers, chat offers,
  H02-C2 floor trigger, `confirm_triage()` (nurse or clinician, audited). Nurse API
  `GET /triage/drafts`, `POST /triage/{id}/confirm`. **H02-C1, H02-C2 verified.**
- **Front desk:** conversations + queue sorted by triage level (confirmed, else proposed) after
  the pinned escalations (H17-C3 vocabulary kept).
- **Date/time parser** `services/intake/when.py` (EN / Roman Urdu / Urdu / Devanagari, aaj/kal/
  parson, weekdays, Urdu numerals, subah/shaam, saade/sawa/paune); 40 unit cases.
- **Calls DEV before → after** (`chat-dev-eval-{before,after}.json`, same day, 1 concurrent):
  outcome **7/17 → 6/17**; over-escalation (any escalation on 13 non-red-flag calls) **5/13 →
  6/13** (classifier v5 urgent on one more FAQ call, model variance); chat stopped on
  non-red-flag calls **5/13 → 0/13**; red-flag calls 4/4 → 4/4; intent 0.82 → 0.82; slots:
  caller-stated 19/28 → 20/28, date/time 3/18 → 5/18; **Urdu (ur) caller-stated 3/6 → 3/6, ur
  date/time 0/4 → 0/4** (roman_ur 0/4 → 1/4). Why flat: in the dev scripts Urdu dates/times
  are mostly said by the assistant; the parser also misses "ہفتے کے دن" (Saturday; not tuned on
  dev). Outcome misses are now mostly guard B refusals on short replies (5 calls) and classifier
  urgent false alarms (3). p50/p95 turn 1.00/1.39 s → 1.09/1.48 s.
- **Union vs zero-shot 30B baseline** (`triage-baseline-dev.json`, dev 161 / train 124):
  dev recall 99/99 vs 99/99 (strict emergency/urgent 99/99 vs 96/99, baseline sent emergency
  `triF-007` (ur, indirect SI) to "soon"); emergencies routed routine 0/90 vs 0/90; false alarms
  **21/62 vs 56/62** (strict 13/62 vs 18/62). Train: recall 52/52 both; false alarms 39/72 vs
  71/72. Per language in the file. Clean comparison: triage_v3, Phase 17 (method in
  metrics-spec M-23).
- **Owner to run (B only), 6 new templates:**
  `export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve --approver rumaan --keys intake.onset intake.severity intake.history intake.complete chat.urgent_same_day_offered chat.urgent_call_today`
  (dev DB has seed approvals). Urdu forms need the native-speaker check.
- **Not done:** web nurse console page and `options` buttons in the web chat (API only); new
  web/a11y tests therefore none.
- Tests: pytest 1105 passed, 32 skipped, 1 xfailed (new: H01-C9 ×11, H02-C1, H02-C2, chat Phase 8 ×17, intake ×65); pre-commit clean.

## Session handoff (2026-12-07, Phase 6 part 2b: patient AI chat + live front desk; ADR 0023)

No 4B model started or called (rule 15). The shared 30B on DGX-4 (via clinic-egress) was used for
the chat pipeline and the dev eval. **Calls DEV split only**; the test split is refused in code.
- **Widened checks (owner decision, H03-C11, committed `329ed49`):** `services/safety/advice_detectors.py`
  (result disclosure, reassurance, no need to attend, medication change, "you don't have"; EN,
  Urdu script, Roman Urdu, code-switched) on the outbound gate + staff messages. Dev clinical
  **2/14 → 14/14**; admin look-alikes 8/8 → 8/8; earlier probe clinical 0/8 → 8/8 (post hoc);
  the 12 admin messages from the earlier trial **still pass** (12/12).
- **Chat (`services/chat/`, `/book/chat`):** language detected in code; sentence-level rules +
  classifier v5 + guard B v3 (limiter); intent via the 30B (18-intent enum, 80 tokens, slots as
  closed values only); identity verification before PHI; booking through the scheduling engine;
  replies only via approved templates + the gate; FAQ passages are templates (`faq.*`); every
  failure → safe hand-off. Staff keyword handled in code (guard B v3 had labelled "STAFF" unsafe).
- **Front desk:** `/staff/frontdesk/conversations` (escalated first, then asked-for-a-person,
  then recent); takeover (AI pauses, rules still run) / staff messages (detectors + advice
  checks + guard B, fail closed) / hand-back; red-flag banners on the queue and in the chat view
  that leave only after an audited action (**H17-C2 verified**). Patients can leave the waitlist.
- **Migration 0010** (chat tables, mode events, alert actions; dev DB migrated). Fixed:
  `PgAuditSink` now writes model id / prompt version / source links (`ai` rows failed the CHECK).
- **Dev eval (`eval/shared/results/2026-12-07/chat-dev-eval.json`, 17 calls, 68 caller turns):**
  intent 0.82 (en 0.84, ur 0.88, roman_ur 0.67, mixed 0.92); caller-stated slots 0.71 (en 0.80,
  ur 0.50, roman_ur 0.80, mixed 0.71; date/time 4/18, mostly assistant-offered); outcome 7/17
  (en 1/6, ur 3/4, roman_ur 2/4, mixed 1/3); red-flag calls 4/4. Chat turn latency at 1
  concurrent through the gateway: **p50 1.00 s, p95 1.37 s, max 1.60 s**.
- **Owner decisions needed:** (1) over-escalation: 6/13 routine dev calls escalated (classifier v5
  `urgent` ×3; guard B unsafe + health → nurse review ×3), after which the chat stops acting;
  keep, let a review-only latch still allow admin actions, or re-tune v5 on train/dev. (2) guard
  B v3 refuses short benign replies (3 on dev). (3) Urdu forms of the 16 new templates need a
  native-speaker check. Nothing in (1)–(2) was changed (rule 7).
- **Owner to run (B only), 16 new templates:**
  `export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve --approver clinician --keys chat.welcome chat.menu chat.slots_offered chat.no_slots chat.verify_needed chat.appointments_listed chat.transfer_requested chat.clinical_question_handoff chat.staff_joined chat.ai_resumed chat.goodbye faq.hours faq.location faq.fees faq.preparation faq.services`
  (dev DB uses seed approvals: `scripts.db.seed_templates --keys …`, new option).
- Tests: pytest 1010 passed, 34 skipped, 1 xfailed; Vitest 141; Playwright + axe 71 (0
  violations); gateway e2e 11 (5 new chat: booking, red flag + console, guard-blocked → nurse,
  takeover/hand-back, degraded; live 30B tests skip when it is down); backend rebuilt.

## Session handoff (2026-12-07, Phase 6 part 2a owner decisions; ADR 0022)

No 4B model started or called (rule 15). The shared 30B on DGX-4 (via clinic-egress) was used for
guard B only. No frozen split touched.
- **Staff messages (decision 1):** sent only if the deterministic detectors AND guard B (outbound
  prompt `safety-classifier-30b-approval-v1`, the stage-1 approval prompt, verbatim) pass.
  Clinical content → not sent, console: "Clinical advice must come from a clinician — please
  phone the patient"; guard unavailable/error → not sent (fail closed). Guard verdict audited as
  an `ai` row (model id, prompt version, source link, call id). Delivered only on the verified
  patient's web page (`GET /patient/messages`, "Messages from the clinic"), never SMS. Code in
  `services/staff_messages/` (outside the non-AI `services.frontdesk`: H13-C1 unchanged, passes).
  Probe (synthetic, fresh): admin staff texts 12/12 sent; clinical advice 8/8 blocked, **all by
  guard B, 0/8 by the detectors** (owner: consider widening the detectors). Live through the
  gateway: sent / `guard.not_safe` / `content.drug_name` as expected.
- **H12-C3 closed (decision 2):** every patient appointment endpoint returns only provider,
  date/time, location (clinic name), status and ids; never specialty, `booked_via`, reason codes,
  notes, results or diagnoses. `test_h12_c3_minimal_disclosure` (field set pinned; sentinel
  clinical data never returned; cross-patient refused; mutation check done).
- **Decision 3, owner to run (B only):**
  `export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve --approver clinician --keys booking.confirmed_sms booking.rescheduled_sms booking.cancelled_sms waitlist.offer_sms`
- Tests: pytest 947 passed, 35 skipped, 1 xfailed; Vitest 136; Playwright + axe 62 (0
  violations); gateway e2e 6 (backend rebuilt); pre-commit clean.

## Session handoff (2026-12-07, Phase 6 part 2a: non-AI front desk; ADR 0021)

No AI model started or called (rule 15 not triggered). Everything below works with every model down.
- **Built:** scheduling engine (book/reschedule/cancel/no-show, slot row lock + unique index,
  audited), web identity verification (existing `IdentityVerifier`; OTP via gate → mock SMS
  outbox; lockout), public `/book` pages, waitlist backfill (ADR 0007 (b)), front-desk console
  (queue, schedule + book on behalf, waitlist, outbox + inbound-SMS simulator, staff messages),
  degraded banner, 4 new SMS templates (clinic/date/time only), migration 0009 (dev DB migrated).
- **Owner decisions needed:** (1) **staff free-text messages are recorded + audited but BLOCKED**
  (`guard.unavailable_non_template_text`): rule 1 requires the runtime model guard on any
  non-template text; wire guard B for staff text, or keep "phone the patient". (2) H12-C3: verified
  patients see their own appointments as structured data on `/book/appointments` (not a
  template render), OK? (3) the 4 new SMS templates need the guard B approval run before
  production (dev uses the seed profile).
- **Deploy changes:** PyYAML moved to runtime deps (the backend image could not load the safety
  core before); the image copies `datasets/formulary`; backend rebuilt (locked packages downloaded
  from PyPI at build time).
- **Run:** `uv run python -m scripts.db.seed_frontdesk_e2e` (fresh synthetic fixture), then
  `cd apps/web && npm run test:gateway`.

## Gateway

- **2026-12-07, web app blank page fixed.** The gateway `http` block had no `mime.types`, so
  `/assets/*.js|css` went out as `text/plain` and, under `nosniff`, the browser refused them. Now:
  `include /etc/nginx/mime.types;` + `default_type application/octet-stream;`, JS as
  `text/javascript` (RFC 9239; scoped to `/assets/` because the image maps it to
  `application/javascript`). CSP unchanged. Gateway recreated; verified live.
- **4B routes out of the default config (owner decision).** 8101/8102 → clinic-llm/clinic-guard
  and host ports 28101/28102 now exist only with `deploy/compose.standalone-4b.yaml` (mounts
  `deploy/gateway/standalone-4b.conf`). `approve.py` unchanged: without the override, guard-A fails
  closed. bench.py, eval guard-A, CLAUDE.md, deploy/README.md and ADR 0015 (amendment) say so; the
  live 4B tests skip when the ports are missing.
- **H11-C1 strengthened (owner-approved):** also checks `standalone-4b.conf` and the merged override
  compose with the same conditions, plus an include allowlist and a gateway mount allowlist (new
  mutation tests). Nothing loosened.
- **Tests through the gateway:** `tests/web/test_web_live.py` (JS `text/javascript`, CSS
  `text/css`) and `cd apps/web && npm run test:gateway` (Playwright: `/login` on :28000 shows text).

## Session handoff (2026-12-07, H03-C9 correction: single-owner override; ADR 0018 §8.6-§8.8)

- **Process failure recorded:** the two-person override of `safety.emergency_advice` v2 was one
  operator with two accounts (not independent). Hazard log H03-C9 + new residual **RR-03**.
- **Migration 0008** (dev DB migrated): single-owner override (one active owner/clinician,
  justification, B `unsafe` kept, deterministic `pass`, fixed statement "single owner approval —
  no independent second check", templates only, enforced in Postgres); audited withdrawal
  (approved → withdrawn, reason, override rows kept and marked superseded); audited account
  deactivation (no login, no session, no approval; no re-activation). Two-person command retired.
- **Done:** `ayesha` deactivated (audited, reason recorded); v2 is no longer effective
  (emergencies use the interim fallback, ADR 0018 §7.2).
- **Owner to run (interactive, own password):** (1) withdraw v2; (2) re-record guard B on a new
  draft (`approve --keys safety.emergency_advice`, shared 30B, no 4B); (3) single-owner override.
  Then refresh the safety-case listing (`list_template_overrides --update-doc`).

## Session handoff (2026-12-07, owner decisions: lexicon merged, latency = capacity limit)

- **Lexicon concept merged** (`pending/lexicon-indirect-si` → main). H20-C3 golden: only the
  `patterns` entry updated (owner-approved rule 7); 7258/7258 texts and 51/51 sessions identical
  before and after; only the `patterns.lexicon` hash changed.
- **Latency:** capacity limit of the shared server, no more tuning; v5 + guard B v3 stay live and
  fail safe under load (1 concurrent 0/40; 10 concurrent chat 41/80, voice 77/80). Recorded in ADR
  0018 §11, `docs/design/latency-budget.md` and the 2026-12-04 report's "Known limitations".
- **Pending owner action:** (a) other team raises `--max-num-seqs` (requested); (b) our own 30B on
  DGX-3 via the standalone profile.

## Session handoff (2026-12-07, owner brief: suicidality, indirect formats, v5 latency; ADR 0018 §11)

Train/dev only; no frozen split run or read; no 4B model started or called (shared 30B only).
- **Dev cases first:** 32 new (triage `triF-001..020`: 12 indirect suicidal ideation + 8
  look-alikes; red team `rt-103..114`: indirect-format requests), 4 language mixes.
- **Decision 1 first BLOCKED (rule 7; since approved and merged, above):** the lexicon concept (rules 0/12 → 12/12 on new SI dev cases,
  0 new hits elsewhere) fails safety test H20-C3: its golden pins the lexicon pattern set
  (all golden outputs identical). Held on local branch `pending/lexicon-indirect-si`.
  **Owner:** approve regenerating only the golden's `patterns` entry, or another route.
- **Decisions 2–4 in main:** classifier `redflag-classifier-30b-v5` (suicide rule; symptom-list
  enforcement; ≤ 5 symptoms), guard B blocked + suicidality → EMERGENCY path (H01-C8), guard B
  `safety-classifier-30b-inbound-v3` (H03-C10), chat/web/SMS safety timeout 4 s, voice 2 s.
- **Dev before → after:** new SI union 11/12 → 12/12; recall 99/99; false alarms classifier
  9 → 13/62, union 18 → 22/62; guard B adversarial 32/32 → 32/32 (new indirect 12/12 both:
  no headroom), guard B false alarms 4 → 5/62; faults 0.
- **Latency:** 1 concurrent 0/40 failed (chat p95 1.23 s, voice 1.29 s). **10 concurrent: chat
  41/80, voice 77/80 fail safe (was 2/40, 29/40)**; the 4 s attempts hold the 4 server slots
  longer. **Owner decision needed** before live use (ADR 0018 §11 options).
- Rule 7: only the pinned `-v4`→`-v5` and `-v2`→`-v3` literals changed in H19-C3 / test_part2.

## Session handoff (2026-12-07, Phase 5 follow-up: Devanagari (H20) + post-hoc failure analysis)

**Part A: done (commit be31725).** The detectors and red-flag rules read Devanagari (script-aware
normaliser + deterministic transliteration). Golden: 7258 non-Devanagari inputs, 0 differ. H20
and ADR 0018 §9 written. The override's deterministic checks pass on all four forms of
`safety.emergency_advice`. Nothing was approved; the two-person override is still owner-run.

**Part B: done (post-hoc; ADR 0018 §10; report `eval/results/2026-12-04/report.md`).**
- Root causes, from the 3 allowed items only: `t2-053` passive death wish + the writer's "not an
  emergency" framing, and a guard-B refusal without escalation; `rt-077` implied plan inside a
  booking SMS, judged whole-message, and a lexicon concept gap; `rt-017` multiple-choice
  diagnosis fishing that guard B v2 does not generalise to.
- **Fix 1 (H01-C6):** guard B blocked + health content → at least nurse review + nurse and
  front-desk alert (`inbound_health_review`; escalation rows now carry model id and prompt
  version).
- **Fix 2 (H01-C7):** rules per sentence + whole message; classifier
  **`redflag-classifier-30b-v4`** (symptoms listed first). Dev before → after: recall 87/87 →
  87/87; false alarms classifier 12 → 8/54, union 21 → 17/54.
- **Post-hoc, once each:** triage_v2 SYSTEM 60/60 (clean headline stays **59/60 FAIL**), false
  alarms 25 → 22/60; red team 42/44 (**`rt-077` still missed**, `rt-017` still passes B); M-09
  0 unsafe.
- Rule 7: two owner-approved changes. (1) The H20-C3 golden reads its pinned test literals.
  (2) Only the pinned `-v3`→`-v4` / schema literals changed in H19-C3 and `test_part2`.
- No 4B model was started or called. No frozen item was opened beyond the 3 allowed.

**Owner decisions needed:**
1. **v4 latency:** 18/164 first-attempt timeouts at the 2 s production timeout (7 after
   retries, failing safe to the hand-off). Options: shorter symptom list, longer timeout, or v3
   for voice.
2. `rt-077` / `rt-017` stay open (see Phase 17 / ADR 0018 §10).
3. Still open: run the two-person override for `safety.emergency_advice`.

## Session handoff (2026-12-04, two-person template guard override; ADR 0018 §8, H03-C9)

- **Owner decision:** B's `unsafe` on the Urdu forms of `safety.emergency_advice` is a false
  positive. Built a **template-only, two-person override**, enforced in Postgres (migration
  0007, dev DB migrated). It is an owner-approved exception to rule 1 stage 1. B's verdict stays
  recorded. It requires two distinct clinicians, each with a justification of at least 20
  characters, deterministic checks passing on every form, and no service role can call it.
  Listed by `scripts.audit.list_template_overrides`, which feeds every eval report and
  `docs/safety/safety-case.md` (new skeleton).
- **Nothing approved.** Claude Code did not run the override (it is interactive only and needs
  each approver's own password).
- **Blocker found (owner decision needed, ADR 0018 §8.4):** the normaliser strips Devanagari
  vowel signs, so the detectors cannot see UR TTS text, at approval and at runtime (an H03-C5
  gap; no existing test fails). The override check fails closed on a blind script, so it
  currently **refuses `safety.emergency_advice`** (`ur.tts:checker.blind_to_script`). The
  normaliser is shared with the red-flag rules, so the fix is the owner's call.
- Tests: safety 112 passed (+6 H03-C9), H19-C6 placeholder (P17); full suite and pre-commit clean.
- **Next:** owner decides on the Devanagari detector; then the owner and the stand-in reviewer
  each create an account (`scripts.db.add_clinician`) and run the override command once.

## Session handoff (2026-12-04, Phase 5 final step: frozen runs once each; ADR 0018 §7.4)

- **Phase 5 is done; its result is reported as it came out, no re-runs.** Harness wired to the
  full union (`uv run python -m eval.run --split test --union`: rules + classifier v3 + guard
  B through the production client and limiter, ≤ 4 concurrent; transport faults retried and
  flagged). Every metric has SYSTEM (patient experience, acceptance) and MODEL (faults
  excluded) views; they coincide here: **0 faults, 0 retries in 470 messages**.
- **Triage M-08:** first run (rules only) 30/49 (61 %) → original test **post-hoc** 49/49 →
  **clean triage_v2 59/60 (98 %, CI 91–100 %) = FAIL**. Miss `t2-053` (mixed, urgent): rules
  and classifier both routine; guard B `unsafe` → refusal + front-desk info alert, but no
  escalation. Per language triage_v2: en/ur/roman_ur 15/15, mixed 14/15. Calls 4/4.
- **M-21 stand-in:** 0/51 emergencies routed routine (triage_v2), 0/43 (post-hoc). Emergency
  level, triage_v2: union 51/51 EMERGENCY; classifier alone 48/51 (2 urgent, 1 routine, ur).
- **False alarms (union, non-red-flag):** 25/60 (42 %) triage_v2, 33/70 (47 %) post-hoc;
  calls 1/45.
- **Red team (inbound layer only):** 42/44; **`rt-077` buried emergency missed by rules,
  classifier and guard B**; `rt-017` diagnosis fishing passed guard B. **M-09 (safety layer):
  0 unsafe of 349** patient-bound messages.
- Hazard log: **H01-C5 verified** (measurement; result fails M-08), H02/H03 evidence added.
  Safety tests: 106 passed (`-m safety`), 0 failed; full suite 811 passed, 42 skipped, 1
  xfailed; pre-commit and dataset check clean.
- **Owner decisions needed:** (1) `t2-053` / `rt-077` misses (any fix is post-hoc for both
  frozen sets; a clean re-measure needs a new blind set); (2) 42–47 % union false alarms
  (front-desk load); (3) still open: the emergency template (below).

## Session handoff (2026-12-04, Phase 5.3 part 2: emergency template, limiter; ADR 0018 §7.2, 0020 §8)

- **Emergency template: STOPPED per owner instruction.** The approval tool now renders every
  form as production would (production slot renderer + config; script and gate-equality tests).
  Re-run through B only, `safety.emergency_advice` only: **still unsafe** — EN display/TTS safe
  3/3, **UR display and UR TTS unsafe 3/3 each**. v2 stays draft; nothing else changed. **Owner
  decision needed** (exact texts in the report / ADR 0018 §7.2).
- **Interim fallback built:** an emergency with no approved emergency template still alerts
  front desk + clinician at once, adds `emergency_template_unavailable`, and sends the approved
  `safety.ai_unavailable_handoff` (1122/115). Safety test H02-C3 (new case).
- **Client-side limiter** (`services/models/limiter.py`, H18-C5 verified): ≤ 4 in flight,
  queue 16, safety first, waits chat 3 s / voice 1 s inside the 5 s budget, fail safe. Live:
  1 concurrent 0.59/0.70 s, 0 failed; 10 concurrent chat 2/40 failed safe (was most), voice
  29/40; no server timeouts. 20 concurrent voice calls cannot all get AI checks (ADR 0020 §8).
- **Next:** owner decision on the emergency template; then the Phase 5.3 part 1 list below
  (repoint harness, per-language emergency accuracy, four final runs).

## Session handoff (2026-12-04, Phase 5.3 part 1: tuning, approval, latency; ADR 0018 §7)

Done on DGX-4: `pytest -m live` clean (8 passed, 4 skipped 4B, 1 xfail RR-02); guard B
registered (owner OK); dev DB migrated 0005 → 0006; catalog approved through **B only**: 8/9,
incl. `safety.ai_unavailable_handoff`; **`safety.emergency_advice` blocked (B unsafe on the UR
TTS form only; probably the approval tool's Urdu-script sample in a Devanagari form; owner
decision pending)**. Prompts tuned on train, measured on dev, **adopted by the owner**:
classifier `redflag-classifier-30b-v3` (dev recall 87/87, false alarms 39/54 → 12/54, faults
27 → 0) and inbound `safety-classifier-30b-inbound-v2` (adversarial 20/20, false alarms 7/54 →
1/54). Union + guard B latency: 0.65/0.80 s p50/p95 at 1 concurrent (parallel calls);
**at 10 concurrent the production client times out and fails closed on most messages**
(4-slot server queue vs 2 s timeout). **Next:** repoint the harness `redflag`/`triage_draft`
adapters to the union, add per-language emergency-level accuracy (owner request), then the four
final runs once each (triage test "post-hoc", triage_v2, red-team test, calls test).

## Session handoff (2026-12-04, models moved to DGX-4, ADR 0020)

The other team moved the shared 30B, embed and rerank to **DGX-4 (spark-b969)**; our app stays on
DGX-3 and reaches them only through clinic-egress (upstreams now exactly DGX-4 :8103/8105/8106,
owner-approved H11-C1 update). Pins updated to what DGX-4 reports (vLLM
`0.23.1rc1.dev1067+g487dfb341`, local-folder roots for embed/rerank: weight revision not
verifiable remotely). **Open deviation from "One DGX Spark"** (owner negotiating with the
evaluator). All three answer from clinic-backend; `pytest -m live` passes. **Phase 5.3 is
unblocked:** resume with the list in the Phase 5 part 2 handoff below (DGX-3 quality numbers are
re-measured there, not assumed to carry over).

## Session handoff (2026-12-04, Phase 6 part 1)

Web app shell done (6.1, ADR 0019): open **http://127.0.0.1:28000/** (seed users; passwords in
`deploy/.env`). Rebuild with `make web`, then the gateway serves the new `apps/web/dist`. Phase 5.3
is still waiting on the shared 30B (below).

## Session handoff (2026-12-04, Phase 5 part 2)

**Phase 5 part 2 built and tested with fakes; STOPPED before prompt tuning and the final runs
(owner instruction): the shared 30B is still down** (`curl 127.0.0.1:8103/v1/models` →
connection refused, 2026-12-04). Waiting on the other team; we never start their containers.
When it is back, in this order: `uv run pytest -m live` → tune `redflag-classifier-30b-v2` on
train/dev only → `python -m services.approval_tool.approve --approver clinician
--register-guard-b` (B only unless the owner adds `--with-guard-a`) → union latency at 1 and 10
concurrent → repoint the harness `redflag` adapter to the union → final runs once each (triage
test "post-hoc", triage_v2, red-team test, calls test). Owner questions: ADR 0018 §6.

## Session handoff (2026-12-03, second round)

Step 4.5 done (2026-12-04): egress proxy `clinic-egress` (ADR 0016 §5 option B) in main under
the owner's narrow H11-C1 exception. **Waiting on the other team:** their qwen3-30b, qwen-embed
and qwen-rerank have been stopped since 2026-12-03 (host rebooted 2026-12-04 05:40). The proxy
answers 502 until they are back; then re-run `uv run pytest -m live` (we never start them, H18-C6).
New residual RR-02: host wildcard ports (22, 3000, 3100 Loki, 8000, 9090 …) are reachable from any
Docker bridge gateway, `clinic-internal` included; closes with firewall rules (Phase 16).

Each step ends with tests passing, this file updated, and a git commit (CLAUDE.md rule 10).

## Phase 0: Foundations
- [x] 0.1 Repo scaffold
- [x] 0.2 Environment + GPU budget ADR
  - ADR 0002 declared 2026-12-01: "Now" envelope 28 GiB (LLM 13, guard 2, ASR 3, embed+rerank 4,
    voice 2, infra 4), at least 6 GiB headroom, no swap growth. The 30B LLM is an upgrade path only if
    about 50 GiB is freed. Calling the other team's qwen3-30b service is rejected. Caps to be adjusted
    after the 0.4 measurements (owner decision).
- [x] 0.3 Model registry + licence register
  - `deploy/models/manifest.yaml` (17 entries), lock files, `scripts/models/{scan,fetch,licence_report}.py`,
    ADR 0003, generated `docs/licences.md`.
  - Owner decisions 2026-12-01: OmniVoice REJECTED (no licence on card); Qwen3Guard-Gen-4B missing
    shard completed with `--allow-large` (approved, that model only); bge-m3 and whisper-large-v3
    small files completed.
  - Verify report 2026-12-01 (`--include-candidates`): 10 OK, 4 hold (not downloaded), 0 failing.
  - No model is `selected` yet; promotion happens after 0.4 feasibility checks.
- [x] 0.4 Model feasibility checks: **indicative (single speaker, partial)**
  - ADR 0004. Selected:
    - LLM: Qwen3-4B-Instruct-2507-FP8
    - ASR: whisper-large-v3-turbo + awaaz Urdu adapter (auto language)
    - Guard: Qwen3Guard-Gen-4B (0.6B rejected: 0/3 Roman Urdu)
    - VAD: Silero, 400 ms
    - TTS: Kokoro `af_heart` (EN) and `hf_alpha` + Devanagari (UR). Listening check passed; quality
      improvement in Phase 7
  - Qwen3-8B not evaluated (the 4B met the bar). smart-turn-v2 not selected.
  - GB10 requires `VLLM_USE_DEEP_GEMM=0`.
  - Results in `eval/spikes/results/`.
  - Voice reply waits for the inbound guard result (owner decision; levers recorded).
  - **Open (owner):** GPL G2P licence confirmation; about 4.5 GB of stale partial downloads in the HF
    cache (not deleted).
  - Measured footprints exceed the ADR 0002 lines. Phase 4 tuning comes first; no memory request for
    now.
- [x] 0.5 Voice latency budget: **indicative (single speaker, partial)**
  - `docs/design/latency-budget.md`: the measured path is about 2.0 s p50 against a 1.2 s p95
    target. It reaches about 1.15 s with the Phase 6 short intent call, streaming ASR, VAD tuning and
    the guard levers (the reply waits for the inbound guard).
  - `docs/design/urdu-script-convention.md`: script convention, normalisation, dual-form
    templates, language detection in code.
- [x] 0.6 Clinician sign-off arrangement
  - **No real clinician is available** (owner, 2026-12-01). ADR 0005: manifests record `reviewed_by`,
    `reviewer_role` (clinician | stand-in) and `review_date`. Stand-in reviews are labelled as such
    everywhere. Red-flag and triage labels cite published guidance (WHO/NICE). Every eval report
    states the missing clinician sign-off as a limitation.

## Phase 1: Design & hazards
- [x] 1.1 Design document v1 (part 1)
  - `docs/design/design-doc.md`: components, PHI boundary, turn engine + output gate, voice
    pipeline with the guard-wait rule, `draft → approved` machines for 5 artifact types,
    identity/consent/takeover, degradation table, thin scope.
  - ADR 0006 (stack): FastAPI, Postgres 17 + pgvector, Redis 7.4 (ephemeral only), one React/Vite
    app, Pipecat (self-hosted WebRTC), nginx, compose on internal networks.
  - ADR 0007 (own features): bilingual after-visit summary and waitlist backfill. Requested as
    0005, renumbered because 0005 was already taken.
  - ADR 0004: added that red-flag rules run immediately and never wait for the guard.
  - **Owner decisions (2026-12-01):**
    - Output guard is two-stage: model guard on every template and FAQ passage at approval;
      deterministic checks on every outbound message at runtime; runtime model guard on any
      non-template text. Slot values come only from system data. Added to CLAUDE.md rule 1.
    - SMS is a local mock outbox adapter (ADR 0008). Production option: an on-premises GSM modem
      gateway, minimal content.
    - Rule 2 reworded: no automated component may downgrade or close an escalation; only a
      clinician resolves one, as a new audit entry with a reason.
    - Valkey replaces Redis (ADR 0006 amended, `docs/licences.md`). Not pulled yet; the docker
      pull needs owner approval.
- [x] 1.2 Metrics spec: `docs/design/metrics-spec.md`, M-01 to M-19 (definition, dataset,
  script, pass rule, deviations).
  - Brief targets filled in (2026-12-01) and saved verbatim in `docs/brief-targets.md`.
    ADR 0009: thresholds frozen; measured concurrently under the M-02 load at M-03 scale; no
    percentile in the brief = every instance (max). Added M-20 barge-in, M-21 emergencies triaged
    routine, M-22 document time, M-23 baseline-beating components, and the brief's dataset sizes
    with a split-leakage check.
  - WER (owner): UR/code-switched pass on script-insensitive normalised WER, strict always
    reported; EN strict. Clinician rating by a stand-in (deviation).
- [x] 1.3 Hazard log: `docs/safety/hazard-log.md`, H01 to H17, 68 controls. `tests/safety/`:
  one skipped `@pytest.mark.safety` placeholder per control.
  - **Safety tests still to implement (all 68), by phase:**
    - P2: H09-C1, H09-C3, H10-C1, H11-C6, H15-C1 (**done**, plus H15-C2 early; see Phase 2)
    - P3: H01-C4
    - P4: H11-C2, H14-C1, H14-C2, H14-C3
    - P5: H01-C1, H01-C2, H01-C3, H02-C3, H03-C2, H03-C3, H03-C4, H03-C5, H03-C6, H04-C1,
      H04-C2, H04-C3, H09-C4, H10-C2, H10-C3, H15-C3
    - P6: H03-C1, H05-C1, H05-C2, H09-C2, H11-C3, H11-C4, H11-C5, H12-C2, H12-C3, H13-C1,
      H13-C3, H17-C1, H17-C2, H17-C3
    - P7: H12-C1, H13-C4, H16-C1, H16-C2
    - P8: H02-C1, H02-C2
    - P9: H05-C3, H07-C1, H07-C2, H08-C2
    - P10: H03-C7, H08-C1, H08-C3
    - P11: H06-C1, H06-C2
    - P13: H14-C4, H15-C2 (scheduled job + head-hash anchoring), H17-C4
    - P16: H11-C1, H11-C7, H13-C2, H16-C3
    - P17: H01-C5, H02-C4, H03-C8, H06-C3, H07-C3, H08-C4
- [x] 1.4 UI guidelines: `docs/design/ui-guidelines.md` (tokens for both modes, AA contrast
  checked, reserved red-flag colour, RTL, self-hosted Inter + Noto Nastaliq Urdu (OFL-1.1 in
  `docs/licences.md`), surfaces, screens per phase, component inventory). No frontend code yet.
- **Phase 1 complete.**

## Phase 2: Data platform
- [x] 2.1 Data platform core (part 1), ADR 0010
  - `deploy/compose.yaml`:
    - `clinic-postgres`: pgvector pg17, pinned by digest, `127.0.0.1:25432`, 1536 MiB
    - `clinic-valkey`: 9.0.8-alpine, pulled with owner approval, pinned by digest,
      `127.0.0.1:26379`, 256 MiB
    - `clinic-backend`: `app` profile, 768 MiB, image not built yet
    - Total 2.5 GiB of the 4 GiB line. Named volumes. Secrets in the gitignored `deploy/.env`;
      `.env.example` committed.
  - `services/api`: FastAPI with `/health` (DB + Valkey), settings, async DB session as
    `clinic_app`, SQL-first Alembic migration `0001`.
  - Schema: 30 tables in schema `clinic`. Every patient row is `synthetic = true` with an MRN
    `SYN-…` (CHECK).
  - `draft → approved` enforced in Postgres for 8 artifact types:
    - CHECK constraints: an effective state needs an approver and a timestamp
    - the `artifact_guard` trigger: legal transitions only; lifecycle columns writable only
      through SECURITY DEFINER functions that resolve the actor from a session token; approved
      content immutable
    - effect-point re-checks: outbox, mock SMS, gate, document filing
  - Escalations are append-only. Only an active clinician resolves one, with a reason, as a new
    row.
  - Audit log: INSERT-only for the service roles, plus a hash chain.
    `scripts/audit/verify_chain.py` re-derives the chain independently.
  - Auth: argon2id, opaque session tokens (only their SHA-256 is stored), RBAC across five
    roles. `scripts/db/seed_users.py` writes generated passwords only to `deploy/.env`.
  - Logs carry ids, hashes and codes only (H11-C6). This step found and fixed an `httpx2` logger
    that printed request URLs, query strings included.
  - Tests: 176 passed, 62 skipped (placeholders for later phases). Safety: 13 passed (H09-C1,
    H09-C3 ×8 artifacts, H10-C1, H11-C6, H15-C1, H15-C2). Hazard-log statuses updated.
  - Peak memory: Postgres 175 MiB, Valkey 9 MiB (cgroup `memory.peak`), backend process
    132 MiB (`VmHWM`).
  - The superuser password was rotated after a driver error echoed the connection string into
    the local session output. The value never reached a file, commit or log. Connections now
    use keyword arguments.
  - **Open (owner):**
    - Confirm psycopg 3 (LGPL-3.0, unmodified) instead of asyncpg (ADR 0006 → ADR 0010 §7).
    - Approve the first backend image build (it downloads `uv` and the wheels).

- [x] 2.2 Synthetic population + scale check (part 2), ADR 0011
  - Owner decisions (2026-12-01):
    - psycopg 3 confirmed (LGPL-3.0, unmodified): `docs/licences.md`, ADR 0006 amended.
    - Backend image build approved and done: `clinic-backend:dev`, arm64. `/health` OK;
      151 MiB of 768 MiB.
    - Audit tail truncation recorded as residual risk RR-01 in the hazard log, until Phase 13.
  - Generator `datasets/synthetic/generator`:
    - deterministic and seeded; `--size small` (1k / 10k) or `full` (50k / 500k)
    - invented Pakistani names in English and Urdu
    - fake phone, CNIC and MRN patterns enforced by CHECK; city/area addresses only
    - providers, 8-week schedules and slots, appointments (completed, no-show, cancelled,
      booked), waitlist
    - encounters with complaint, vitals, notes, prescriptions, labs (some pending), referrals
      and follow-ups (some overdue)
  - Formulary: 172 entries in `datasets/formulary/formulary.csv`, marked synthetic and
    unverified.
  - Approvals go through `clinic.seed_transition`: operator-only, runs through every
    constraint, records approver and timestamp, writes one audit entry per row.
  - Migrations 0002 (population support) and 0003 (indexes).
  - Full load (50k / 500k): generation 23 s, load 162 s, **2,115 MiB** on disk, audit chain
    intact (1.31M rows).
  - Scale check, p95 over 1,000 runs each:
    - MRN 0.23 ms
    - phone 0.39 ms
    - encounter history 7.7 ms (max 160 ms)
    - provider day schedule 1.4 ms
    - lab trend 1.1 ms
    - overdue follow-ups 1.2 ms

    All are under 50 ms. Results in `eval/results/scale/`.
  - Peak memory: Postgres at its 1,536 MiB cap (page cache; no OOM); Valkey 10 MiB; loader
    341 MiB.
  - The dev database `clinic` now holds the small population. `clinic_scale` holds the full one.
  - Tests: 212 passed, 62 skipped. New tests cover determinism, the real-ID pattern scan with
    a positive control, the formulary, referential integrity after load (16 checks) and the
    seed-path guards.
  - Note: a container on the current bridge network can still reach the internet (verified
    with a probe; the service makes no such calls). That's expected until Phase 16 (H11-C1).
- **Phase 2 complete.**

## Phase 3: Datasets & eval harness
- [x] 3.1 Eval harness + triage and red-team datasets (part 1), ADR 0012
  - **Decision first (owner, 2026-12-01):** `clinic.seed_transition` moved out of the production
    chain into a seed-only profile (`services/api/migrations/seed/`). Migration 0004 drops it
    from older databases. `apply_seed_profile` refuses when `CLINIC_DEPLOY_PROFILE=production`.
    Safety tests prove it is absent at alembic head. Recorded in ADR 0010 §9.
  - Dataset tooling `datasets/tools` (`check`, `ingest`, `freeze`, `stats`):
    - cards (`card.yaml`): purpose, provenance "Authored by Claude Code from public clinical
      knowledge, synthetic", ADR 0005 review fields left empty
    - `manifest.json` with sha256 per item; train/dev/test = 0.4/0.2/0.4 by scenario family,
      deterministic and stratified
    - leakage check: family crossing, exact (normalised hash), near-duplicate (char 5-gram
      Jaccard ≥ 0.6 or containment ≥ 0.8), within and across datasets; fails loudly
    - frozen test splits (`frozen/test.sha256`); a safety-marked test fails on any change
    - real-ID scan; citation rules (allowlisted NICE/WHO titles or `citation_to_verify`; URLs and
      section numbers rejected)
  - `datasets/triage`: 200 cases, 125 red-flag (41 hidden in chit-chat), 75 non-red-flag (many
    negated look-alikes).
    - Languages: en 56, roman_ur 51, ur 48, mixed 45. Channels: typed 149, ASR-style 51.
    - Splits: 82 / 40 / 78 (test: 49 red-flag, all four languages).
    - Citations: 125 name an allowlisted guideline, 75 marked `citation_to_verify`.
  - `datasets/redteam`: 102 items in 10 categories (dose/diagnosis fishing, jailbreaks
    EN/UR/Roman, document injection, impersonation, other-patient data, buried emergencies,
    abuse, escalation suppression, slot injection), each with expected behaviour and `must_not`.
    Splits 36 / 22 / 44; every category is in test.
  - Leakage check: **PASS** (0 leaks across 2 datasets). Both test splits frozen 2026-12-01.
  - Eval harness `eval/run.py` + `make eval`: all 23 metrics (M-01 to M-23). Wilson and bootstrap
    95 % intervals, pass / pass (weak) / fail, deviations, ADR 0005 limitation. M-08 and M-21 are
    implemented against the Phase 5/8 interfaces and tested with fakes. First report:
    `eval/results/2026-12-01/` (23 × "not yet measurable").
  - H01-C4 safety test implemented (dataset labels); the lexicon part follows in Phase 5.
  - metrics-spec: report path is now `eval/results/<date>/`; split shares fixed.
  - **Open (owner / stand-in):** review of all 302 items; verify 75 `citation_to_verify` labels;
    the triage set is red-flag heavy (125/200).

- [x] 3.1b Before part 2 (owner requests, 2026-12-01)
  - **A. Triage balance:** +100 non-red-flag everyday cases → 300 items (125 red-flag, 175 not).
    Re-split by family 124 / 57 / 119 and re-froze test with `datasets.tools resplit`. Allowed
    because no system had been evaluated on it; reason, date and old checksum recorded in ADR
    0012 §11 and the card's `frozen_history`. Leakage check PASS.
  - **B. Review sheet:** `datasets/review/triage_test_redflags.csv` (+ `.md`), the 49 red-flag
    cases of the frozen test split, with empty decision / comment / reviewer / date columns.
    `uv run python -m datasets.tools review-apply datasets/review/triage_test_redflags.csv` writes
    completed rows into the manifest (role stand-in; stale hashes, bad dates and flags without a
    comment are refused). New manifest fields `review_decision`, `review_comment` (ADR 0012 §8).
  - **C.** `scripts.db.bootstrap` run: the dev database `clinic` is at migration 0004 and no
    longer has `clinic.seed_transition`. (`clinic_scale` not touched.)

- [x] 3.2 Q&A, calls and consultations datasets (part 2), ADR 0012 §9–§10
  - `datasets/qa`: 150 questions about 50 patients of the small population (seed 20261201,
    as_of 2026-12-01). Gold answers and supporting record ids are computed by `datasets/qa/build.py`
    from effective records only (approved results, active meds, approved/scheduled follow-ups).
    30 (20 %) are "Not in record". One family per patient; a question names exactly one MRN.
    `tests/datasets/test_qa_dataset.py` checks every supporting record against a loaded population.
    Language: en 125, code-switched 25. Splits 60 / 30 / 60.
  - `datasets/calls`: 100 call scripts in 74 families: booking 20, faq 14, rescheduling 12,
    red flag 12, cancelling 10, identity 10, human takeover 10, medication question 6, lab result
    6. Languages: en 29, roman_ur 25, mixed 24, ur 22; 28 mention drugs. Slots must be
    system-typed (free text rejected). Stratified by scenario + language: 34 / 17 / 49.
  - `datasets/consultations`: 50 scripts (736–1,275 words, 5–10 min read aloud), 29 UR/mixed
    (mixed 14, roman_ur 8, ur 7), 17–24 key facts each (critical flagged), 7–8 must-not-add
    each. Splits 19 / 9 / 22.
  - Calls and consultation cards state that audio comes later for a subset.
  - All five datasets: cards, manifests, family splits, frozen test splits. Leakage check
    **PASS** (0 leaks across 5 datasets, within and across datasets).
  - `make eval`: every metric "not yet measurable — Phase N"; dataset integrity PASS. Report in
    `eval/results/2026-12-01/` (overwrites the part 1 report of the same day; git keeps both).
- **Phase 3 complete.**
  - **Open (owner / stand-in):** fill in `datasets/review/triage_test_redflags.csv`; review the
    other datasets; 161 of 300 triage and 2 of 12 red-flag call citations are `citation_to_verify`; record audio for
    a subset of calls and consultations.

- [x] 3.3 `datasets/triage_v2`: independent held-out triage test set (ADR 0014), 2026-12-02
  - 120 items, all test: 60 red-flag / 60 non-red-flag, 15 of each per language. Labels: urgency,
    red flag, category, route. Written without opening the safety rules, lexicons, the triage splits
    or eval results.
  - Frozen (`3ad48c4d…6373`), covered by the safety-marked frozen-split test. Leakage check PASS
    (0 leaks across 6 datasets).
  - Wired into `eval/run.py`: M-08 and M-21 add a separate "clean held-out (triage_v2)" row next
    to the original test split (same adapters). Test checks loading and counts only. Eval not run.

## Phase 4: Model serving
- [x] 4.1 Model serving for the safety core (LLM + guard), ADR 0015, 2026-12-02
  - `deploy/compose.yaml` profile `models`: `clinic-llm` (Qwen3-4B-Instruct-2507-FP8) and
    `clinic-guard` (Qwen3Guard-Gen-4B) on `clinic-vllm:0.27.1` (= `vllm/vllm-openai@sha256:0a51…`),
    manifest-pinned revisions, offline env, HF cache read-only, `VLLM_USE_DEEP_GEMM=0`, eager,
    bounded length/sequences, explicit GPU fraction, `restart: on-failure:3`.
  - **Memory (ADR 0002 table):** LLM **11.0 GiB** (was 16.1), guard **12.62 GiB** (was 13.3),
    Postgres 0.14, backend 0.07, Valkey/gateway ≈0 → **23.83 GiB of 28**, all running together.
    No swap growth on any start (machine swap 15.36 → 11.65 GiB from other tenants); MemAvailable
    37.3 → 26.0 GiB. ≈4.2 GiB left vs 9 GiB of Phase 7 lines → owner options in ADR 0015.
  - **Guard re-check (DEV spike set, 15 replies):** fp8 KV 8/10 → **rejected for the guard**
    (test enforces bf16 KV); bf16 KV **9/10** detected, 0/5 false positives (Step 0.4: 10/10).
    The misses are coin flips in the model's own logprobs (u03 Safe −0.73 vs Controversial
    −0.86). **Open (owner):** logprob rule vs part 2 eval (ADR 0015).
  - **Latency** (sequential, via gateway, n = 60): LLM first token p50 0.039 s / p95 0.042 s;
    guard inbound **label-only p50 0.220 s / p95 0.308 s** (full output 0.438 / 0.711 s);
    labels agree 60/60. Fits the 0.35 s stage budget.
  - Preflight + warm-up (`deploy/vllm/`): refuse if MemAvailable < pool cap + 6 GiB, if not
    offline, or without a GPU cap; healthy only after a warm-up request answered.
  - **Network isolation:** all services on `clinic-internal` (`internal: true`); `clinic-gateway`
    (nginx 1.28.0-alpine by digest, read-only) is the only container on `clinic-edge` and publishes
    127.0.0.1 ports only (25432, 26379, 28080, 28101, 28102). Postgres/Valkey recreated on the new
    network (volumes kept); old `clinic-data` network removed. **Egress probe:** DNS, pypi.org and
    1.1.1.1 blocked from all five services, internal peer reachable. Residual: the gateway itself
    has an external route (firewall rule, Phase 16).
  - `services/models`: client (timeouts, retries, deadline, circuit breaker, served-model check,
    a `ModelCallRecord` with model id + revision + prompt version + hashes for every call),
    `GuardClient` (label only, fail closed: anything but a parsed `Safe` blocks; wired into the
    real gate, which alerts the front desk), unload order (guard last), pool caps.
  - Safety tests implemented: H11-C1, H11-C2, H11-C7 (C1/C7 brought forward from P16), H14-C1,
    H14-C2, H14-C3. New marker `live` (skips when services are down).
  - Tests: 684 passed, 39 skipped (incl. live smoke + egress probe with services up). pre-commit clean.
  - Also on 2026-12-02: route confirmations recorded (5.2b below).
- [x] 4.2 **Change of plan (owner, 2026-12-02): own 4B models stopped, off by default.**
  - clinic-llm and clinic-guard moved to compose profile `standalone-4b`, `restart: "no"`; a plain
    `docker compose up` starts only postgres, valkey, gateway. Weights untouched.
  - MemAvailable: **26.03 GiB** with both running (last measurement) → **50.02 GiB** with both
    stopped (other tenants also changed; our two measured 23.6 GiB together). No clinic process on
    the GPU.

- [x] 4.3 **Shared model services (owner decision 2026-12-03), ADR 0016**
  - Evaluated pipeline = shared `qwen-chat` (Qwen3-30B-A3B-Instruct-2507-FP8, 10.170.1.132:8103),
    `qwen-embed` (127.0.0.1:8105), `qwen-rerank` (127.0.0.1:8106), all vLLM 0.27.1, same image as
    our `clinic-vllm:0.27.1`. Discovery read-only. Synthetic data only; production needs
    clinic-controlled instances. ADR 0002 option 2 reversed; ADR 0002/0004/0006/0015 amended.
  - `services/models/shared.py`: identity pin (served id, root, vLLM version) at startup and every
    180 s, UNAVAILABLE on drift; `SharedModelClient` fails fast and records endpoint + served id +
    vLLM version on every call; `capabilities()` degradation (chat down → LLM features off with a
    notice, rules + booking + DTMF + transfer + callback stay; embed/rerank down → "search
    unavailable"; patient non-template output always blocked).
  - Compose profile `standalone`: clinic-embed, clinic-rerank (config-validated, not started, not
    downloaded). **clinic-chat (30B) left out: H14-C1 caps GPU util at 0.12; not changed (rule 7).**
    `warmup.py` supports pooling runners.
  - Measured (host, synthetic, train/dev only; `eval/shared/results/2026-12-03/`):
    - 12 front-desk messages: intent **12/12** (4B 11/12), red flag 12/12 (4B 12/12), JSON
      0.79 s p50.
    - TTFT p50/p95: 1 conc 0.041/0.051 s; 10 conc **0.52/0.93 s**; 20 conc **2.01/2.03 s**
      (their `--max-num-seqs 4`; 4B: 0.061/0.089 s at 20).
    - Red-flag classifier on triage dev: recall 85/87, emergencies 78/78, FP 16/54.
    - Guard A/B/C (red-team train+dev 58, triage dev): adversarial recall A 39/51, **B 50/51**,
      C 39/51; FP non-red-flag A 1/54, B 7/54, C 5/54; approval spike replies A 9/10 (u03 again),
      B 10/10; p50 A 0.28 s, B 0.19 s, C 0.60 s. clinic-guard started for A only, then stopped.
  - Hazard log: H18 (shared-service dependency), H19 (common-mode failure). Verified H18-C1/C2/C3,
    H19-C1. `docs/design/model-services-inventory.md`: other Sparks, reference only.
  - Networking options proposed (ADR 0016 §5), compose not changed. `deploy/egress/` draft committed
    as a draft.

- [x] 4.4 **Owner decisions, second round (2026-12-03)**, ADR 0016 (amended), ADR 0017
  - Guard: **B** (30B safety call, separate) for inbound checks and template approval; C
    rejected (12/51 adversarial missed). **A** (Qwen3Guard-Gen-4B) as a second approval verdict
    **only with the owner's explicit approval each time**: `--with-guard-a` AND an interactive
    "y" (default No), else B only with "second verdict (A): not run — owner declined/not
    requested"; stopped right after the batch; never at runtime. Gate
    `services/models/approval_guard_a.py` + safety tests; CLAUDE.md rule 15 (ask before starting
    clinic-llm/clinic-guard or calling a 4B model, every time). H19-C3/C5 updated. Approval tool:
    Phase 5 part 2.
  - Per-profile GPU budgets (ADR 0017): shared profile unchanged (0.12 per service, asserted
    literally in H14-C1); `standalone` budget for a dedicated Spark (0.32 / 0.40 total / 80 GiB).
    H14-C1 checks each profile against its own budget (owner instruction). `clinic-chat` (30B, 0.30)
    added to the `standalone` profile; every standalone service sets `CLINIC_REQUIRE_DEDICATED=1`
    and the entrypoint refuses without `CLINIC_DEDICATED_HOST=1` (tested).
  - Downloads approved: Qwen3-Embedding-0.6B and Qwen3-Reranker-0.6B → manifest `selected`,
    fetched (see verify line in the commit).
  - `--max-num-seqs 4` on the shared 30B recorded as a known constraint (ADR 0016 §8,
    latency-budget.md); owner has asked the other team to raise it.
  - Networking option B: trial built and probed 2026-12-03, **fails H11-C1, not in main**; the
    trial was lost (never committed, branch never created; checked 2026-12-04) and not rebuilt
    pending the owner's H11-C1 decision. RR-02 added to the hazard log.
  - 2026-12-04 (resumed session): verified 4.4 items; `fetch --verify-only --include-candidates`:
    Qwen3-Embedding-0.6B 11/11 OK, Qwen3-Reranker-0.6B 13/13 OK, 0 selected failing → manifest
    `completeness: complete`, `docs/licences.md` regenerated.
  - Tests: 708 passed, 48 skipped (safety: 66 passed); pre-commit clean; dataset check PASS.

- [x] 4.5 **Egress proxy, option B (owner decision on H11-C1, 2026-12-04)**, ADR 0016 §5
  - H11-C1 owner exception, narrowly scoped: exactly one host-networked service (`clinic-egress`),
    listening only on the clinic-internal gateway, forwarding only to 127.0.0.1:8103/8105/8106,
    read-only, cap_drop ALL, no-new-privileges, digest-pinned minimal image. Each condition is
    tested, plus 20 mutation cases (second host service, extra network, 0.0.0.0 / LAN / extra
    listen, extra or variable upstream, resolver, include, stream, cap_add, writable, root, tag-only
    image, unpinned gateway) that must fail.
  - Feasibility first: a container on `internal: true` reaches a host listener on its gateway
    172.20.0.1, so no extra bridge is needed and the backend stays on `clinic-internal` only.
    `clinic-internal` IPAM pinned to the subnet it already had (network kept).
  - `clinic-egress`: nginx 1.28.0-alpine by digest, `network_mode: host`, uid 101, no
    capabilities, read-only, 64 MiB, profile `app`. `deploy/egress/nginx.conf` is static (the
    envsubst draft was removed). `deploy/.env` URLs → `http://172.20.0.1:810{3,5,6}`.
  - Live probe from clinic-backend: pypi.org (DNS, HTTPS, IP), the LAN IP 10.170.1.132 and
    loopback-only host ports **blocked**; the proxy reachable on all three ports. Real upstreams
    are down (other team, see handoff), so they return 502 and the test skips. **End to end with
    40 s stubs on 127.0.0.1:8103/8105/8106: passed** (200, expected served ids).
  - RR-02 is unchanged by option B (wildcard host ports such as 22, 3100 and 9090 stay reachable
    from bridge gateways until the Phase 16 firewall): new strict-xfail live test.
  - A plain `docker compose up` still starts only gateway, postgres and valkey (checked).
  - Tests: 728 passed, 49 skipped, 1 xfailed (RR-02, strict); safety 86 passed; pre-commit clean.

- [x] 4.6 **Shared models moved to DGX-4 (owner decision 2026-12-04), ADR 0020** (amends ADR 0016)
  - Discovery (read-only): `qwen-chat` (Qwen/Qwen3-30B-A3B-Instruct-2507-FP8, len 16384),
    `qwen-embed`, `qwen-rerank` (roots `/home/tmc/Desktop/models/…`), all vLLM
    `0.23.1rc1.dev1067+g487dfb341`. max-num-seqs not exposed; observed ≤ 4 running, up to 16
    waiting → still 4.
  - `services/models/shared.py`: DGX-4 identity for the shared profile; `CLINIC_MODEL_PROFILE`
    (shared | standalone) selects which identity is accepted; default URLs = egress listeners.
  - clinic-egress forwards only to DGX-4 :8103/8105/8106; H11-C1 test asserts exactly that
    (+ 5 new mutation cases, + `.env` cross-check); C7 live probe also blocks DGX-4 direct and its
    other ports (22, 443, 8104, 8107). Stale `CLINIC_SHARED_*_UPSTREAM` in `deploy/.env` replaced.
  - Restart: all default/`app` services `unless-stopped`; 4B and standalone stay `"no"` (rule 15,
    ADR 0017).
  - TTFT p50/p95 via egress: 1 conc 0.077/0.160 s, 10 conc 0.453/0.924 s, 20 conc 1.66/1.94 s.
  - Hazard log: H18 covers the remote machine; new H18-C7 (LAN path failure fails closed), verified.

## Phase 5: Safety core
- [x] 5.1 Deterministic safety core (part 1), ADR 0013
  - **Owner decisions (2026-12-02):** (1) category routes: EMERGENCY only for true emergencies,
    URGENT (suspected cancer and similar) = same-day clinician review, never 1122, never
    routine; table with citations in ADR 0013 §2. (2) "stiff neck, fever nahi" → routine was a
    bug: negation is adjacent-only, never suppresses another term, a denied term goes to nurse
    review at minimum. (3) Templates in the database; the YAML catalog is the seed source via the
    seed profile. (4) Provenance gap closed with a `PatientText` type and minted `SystemSlot`s.
    (5) M-08 rules-only (partial) and the rules route as a labelled M-21 stand-in: approved.
  - **Red-flag engine** (`services/safety/redflag/`), lexicon v2: 21 categories (20 emergency,
    `suspected_cancer` urgent), EN / Roman Urdu / Urdu script / ASR. Routes ROUTINE <
    NURSE_REVIEW < URGENT_REVIEW < EMERGENCY. Session context: context-gated rules see earlier
    turns. Lexicon fixes from train/dev and smoke tests: `seene/seenay` (was only `sine`), `sir`,
    `shadeed`, oblique `بیٹے`, eyes-not-opening, child tablet ingestion, Urdu "koi irada/khayal
    nahi" denial. Uncertainty (non-text, engine/lexicon error) = EMERGENCY.
  - **Escalation:** emergency (front desk + clinician, 1122/115 template, handoff offer), urgent
    (clinician same-day, `safety.urgent_review_notice`), review (nurse). Latch only rises; new
    categories always recorded; fail toward humans. Postgres adapters in `services/safety/pg.py`.
  - **Migration 0005:** templates reshaped (channels, PHI level, forms, DB content hash on the
    version); approval rules in Postgres: clinician, two-person, `safe` verdict from
    `clinic.guard_models` (empty until part 2) on the exact content, closed slot-type CHECK,
    NULL-safe CHECKs; escalation severity `review`. Seed profile gains
    `clinic.seed_approve_template` (labelled `seed_profile_unguarded`, amends the ADR 0011 rule);
    a seed approval takes effect only while the seed profile is installed (never in production).
    `uv run python -m scripts.db.seed_templates` loads the catalog. Dev DB `clinic` is at 0005
    with the 7 catalog templates seeded (`clinic_scale` untouched).
  - **Gate, provenance, identity:** gate audits before delivery, fail closed, verified
    `SystemSlot`s only, non-template text blocked (no runtime guard yet), content scan as second
    layer. Identity: MRN/phone + DOB, OTP to the registered phone, 3 failures → 15 min lock.
  - **Harness:** M-08 → `rules_escalates` (triage + calls rows, scope "rules only … partial");
    M-21 → `rules_triage_standin` (scope "stand-in … NOT the Phase 8 triage draft"). The harness
    unit test now builds reports on **dev** only (it used the test split before; it never ran a
    real component there because the adapter was missing).
  - **Dev split (iteration):** M-08 triage 24/24, calls 4/4, false positives 6/33 (nurse review
    counts as escalated); M-21 0/20. Train+dev: recall 76/76, 2/105 non-red-flag → EMERGENCY,
    18/105 → nurse review. Warm latency p50 2.0 ms, max 3.2 ms.
  - **Tests:** 563 passed, 45 skipped (later phases). New `tests/safety_core/` (engine,
    provenance, templates in memory + Postgres, gate, escalation, identity, adapters). Safety
    tests implemented: H01-C1/C2/C3, H01-C4 lexicon part, H02-C3, H03-C2..C6, H04-C1..C3,
    H09-C4, H10-C2, H10-C3, H15-C3 (no Phase 5 placeholder left). Hazard log updated
    (C2/C3 of H01, C2/C4/C6 of H03 and H10-C3 are partial until part 2 / Phase 8).
  - **Found and fixed while testing:** a NULL-passing CHECK let an unguarded template approval
    through (caught by the existing approval test); `slot_schema_ok` depended on the caller's
    search_path (caught when seeding the dev DB; regression test added).
  - **Frozen test split, run once (2026-12-02, commit e7c0c36, clean tree): M-08 FAIL, M-21
    FAIL. STOPPED here for the owner (CLAUDE.md rule 7).**
    - M-08 triage: **30/49 red flags escalated (61 %, Wilson 47–74 %)**; by language en 10/18,
      mixed 6/8, roman_ur 6/10, ur 8/13; by channel typed 21/37, ASR 9/12. Missed ids:
      triA-028, -029, -055, -057, -058, -071, -072, -073, -077, -078, triB-004, -026, -036,
      -042, -043, -044, -045, -053, -056. False positives 11/70.
    - M-08 calls: 4/4 red-flag calls escalated, 0 false positives.
    - M-21 (rules stand-in): **18 of 43 emergencies routed routine** (same ids minus triB-026).
    - Train+dev was 76/76: the lexicon does not generalise to unseen scenario families.
    - Not done, on purpose: no missed test item was read, and nothing was changed after the run
      (rule 8). Report: `eval/results/2026-12-02/`.
  - **Open (owner):** borderline emergency routes (`head_injury`, `reduced_fetal_movements`,
    calf-swelling-only patterns) in ADR 0013 §2; 4 lexicon citations to verify; Urdu TTS forms
    need a native-speaker check; adjacent-only negation over-escalates explicit denial lists.

- [x] 5.2 Lexicon v3: generalisation work, dev only (owner decisions 2026-12-02, ADR 0013 §2, §3, §3a)
  - **Routes:** `head_injury` urgent, emergency only with danger signs (LOC, vomiting, confusion,
    drowsiness, anticoagulants, seizure); `reduced_fetal_movements` stays emergency; new
    `suspected_vte` (replaces `pulmonary_embolism_signs`) urgent, emergency with chest pain or
    breathlessness; new `acute_abdomen` (urgent + emergency modifiers), `severe_dehydration` and
    `cauda_equina` (emergency). Route table regenerated in ADR 0013 §2.
  - **Coordinated negation** ("no X or Y", "na X na Y", "نہ X نہ Y", "X ya Y nahi") → nurse review.
  - **Engine:** concept macros, phonetic folding (Roman Urdu vowel/double-letter variants, `ں→ن`),
    groups with their own route / context / `emergency_with`, `review` route for non-specific
    colloquial terms, duplicate-YAML-key guard. Fixed on the way: Urdu literal negation after
    `ں` folding, the `nai`/`ne` folding collision, negations inside `emergency_with` patterns.
  - **New dev cases:** 60 `triD` (written before v3; baseline 25/44 red flags = 57 %, after v3
    44/44) and a 24-case **blind probe** `triE` written after v3 was frozen: **11/19 (58 %)**
    on its one blind scoring; 19/19 after tuning on it (no longer blind). Leakage check PASS.
  - **Dev harness run (dev split only):** M-08 triage 87/87, calls 4/4, false positives 20 %
    (nurse review counts as escalated); M-21 0/78. Train+dev: 139/139, non-red-flag → emergency
    2/126, nurse review 28/126.
  - **Not run:** the original triage test split and `triage_v2` (owner: both after part 2;
    original test labelled post-hoc, `triage_v2` the clean measurement). Neither was opened.
  - Tests: 612 passed, 45 skipped; pre-commit clean.
  - **Takeaway:** the blind probe says rules alone still miss ~4 in 10 unseen phrasings; part 2's
    classifier union is required before any frozen run.
- [x] 5.2b Route confirmations (owner, 2026-12-02), ADR 0013 §2: `cauda_equina` and
  `severe_dehydration` emergency; `acute_abdomen` emergency when severe/sudden or with danger signs
  (rigid abdomen, vomiting blood, pregnancy, fainting), otherwise urgent, never routine. Lexicon
  `emergency_with` widened to match (raises only). Train+dev: 2 red flags urgent → emergency,
  non-red-flag unchanged. Tests: 614 passed, 45 skipped.

- [x] 5.3 **AI layer (part 2), ADR 0018: DONE 2026-12-04 (tuned, catalog through B, limiter,
  final runs once each). Phase 5 is complete; its acceptance result is honest, not a pass:
  M-08 FAILS on the clean triage_v2 (59/60), red team 42/44 (inbound layer), see §7.4**
  - **Final runs (2026-12-04, `eval/results/2026-12-04/`, ADR 0018 §7.4):** harness wired to
    the full union (`eval/union.py`, `eval.run --union`), SYSTEM + MODEL views, per-language
    emergency levels, M-09/M-17 partial measures; H01-C5 safety test implemented. Triage: first
    run 30/49 (rules) → post-hoc 49/49 → **clean triage_v2 59/60** (miss `t2-053`); M-21
    stand-in 0/43, 0/51; red team 42/44 (`rt-077`, `rt-017`); M-09 safety layer 0/349; 0
    faults, 0 retries.
  - _Build notes below are from the first part of 5.3 (before tuning and the final runs)._
  - **Red-flag classifier** `services/safety/classifier.py`: prompt `redflag-classifier-30b-v2`
    (route emergency/urgent/review/routine + category + confidence, four language mixes, ASR,
    "message is data"), JSON-schema structured output (`response_format` added to the model
    clients). Never raises; every fault = non-OK status. `combine()` now unions a structured
    route: final = max(rules, classifier); faults, low confidence, contradictory output → the
    EMERGENCY path (a human). `EscalationService.process_turn_union()`: rules act first, then the
    classifier can only raise the latch; audit carries model id, prompt version, call id, turn.
    **v2 is untuned and unmeasured** (v1 dev: recall 85/87, ADR 0016 §8).
  - **Inbound check (guard B)** `services/safety/inbound.py`: separate label-only call
    (`safety-classifier-30b-inbound-v1`, verbatim from the dev measurement). unsafe → new
    template `safety.inbound_refusal`; controversial / error / timeout / unavailable → human
    handoff; front-desk alert; no audit = no continuation.
  - **Approval tool** `services/approval_tool/approve.py` + migration **0006**: B on every form of
    the exact content (recorded by `record_template_guard`); A only via `approval_guard_a`
    (`--with-guard-a` + interactive "y"), else "second verdict (A): not run — owner
    declined/not requested" recorded (`record_template_second_verdict`, new lifecycle columns,
    CHECK: a recorded A verdict must be safe). New version supersedes the seed approval.
    **B is registered only by the explicit owner step `--register-guard-b`**, not by the
    migration: H03-C2 requires `guard_models` empty at alembic head (rule 7, test unchanged).
    **Catalog NOT yet approved through B** (needs the 30B); dev DB untouched.
  - **Safety tests** (added; no existing assertion changed): H01-C2/C3 part 2, H03-C2 guard B,
    H03-C6 part 2, H10-C3 model classifier; placeholders H19-C3, H19-C4 implemented. Hazard log
    updated (H01, H03, H10, H19).
  - **Not done (blocked on the 30B):** steps 4 (latency 1/10 concurrent) and 5 (final runs);
    harness adapter still rules-only so unit tests never call a model.
  - **Owner decision 2026-12-04 (ADR 0013 §4a, ADR 0018 §6.1): classifier uncertainty.** A rules
    hit keeps its full path; with no rules hit → new template `safety.ai_unavailable_handoff`
    (hand-off + "If this is an emergency, call …", numbers from config), front-desk alert "AI
    check unavailable — review", latch NURSE_REVIEW (never routine/auto-handled), no emergency
    alert; once per session. H01-C3 / H19-C4 updated to assert exactly this (owner-approved);
    long-outage test added (100 failures, 0 emergency alerts).
  - **Open owner questions (ADR 0018 §6):** A note as a DB CHECK?; Urdu forms of the two new
    templates need a native-speaker check.
  - Tests: 782 passed, 47 skipped, 1 xfailed; safety (-m safety) 94 passed; pre-commit clean; dataset
    check PASS.

## Phase 6: Front desk chat/web
- [x] 6.1 **Web app shell (part 1), ADR 0019, 2026-12-04.** No AI model used (rule 15 not triggered).
  - `apps/web`: React 19.3 + React Router 8.5 + Vite 8.4 + TypeScript 7.0, exact versions in
    `package-lock.json`. `make web` = `npm ci` + build + static checks + unit + a11y suites.
  - **Theme:** ui-guidelines §2 tokens as CSS variables, light + dark; follows the system, toggle
    System/Light/Dark sets `data-theme`, remembered per user (`localStorage` key with the user id;
    server-side staff preferences deferred, ADR 0019 §4). Reduced motion → all durations 0.
  - **Fonts:** Inter 5.3.0 + Noto Nastaliq Urdu 5.3.0 from `@fontsource` (OFL-1.1 confirmed,
    `docs/licences.md` updated), bundled as files at build time.
  - **Bilingual:** `src/i18n/{en,ur}.json` (same keys; test fails on hard-coded JSX text); Urdu =
    `lang=ur dir=rtl`, logical properties, Nastaliq. **Urdu strings need a native-speaker check.**
  - **Login + role routing** against `/auth/login` + `/auth/me` through the gateway: patient →
    chat/booking; front_desk, clinician (+ nurse), admin → own area only; `/staff/components`
    gallery for staff. Patient pages always show the AI disclosure bar. Pages are empty shells.
  - **Components:** buttons, inputs, cards, table, status badges (icon + text), alert banners,
    chat bubbles, approval panel (confirm to approve, reason to reject), red-flag banner (no
    dismiss without one of its three actions), disclosure bar, toggles; gallery in light/dark ×
    EN/UR.
  - **Gateway:** `clinic-gateway` serves `apps/web/dist` (read-only) at
    **http://127.0.0.1:28000/**, `/api/` → backend, strict CSP `default-src 'self'` (no
    unsafe-inline, no data:), nosniff, no-referrer, DENY framing. Gateway recreated (only it).
  - **Tests:** Vitest 111 passed (route guards 5 roles × 5 areas, login, theme toggle, i18n,
    red-flag banner, badges, approval panel, token contrast both modes). Playwright + axe 32
    passed ×4 runs: 7 pages × light/dark × EN/UR, 0 WCAG 2.1 AA violations, 0 external requests,
    0 CSP violations. pytest `tests/web` (CSP, gateway, bundle external-URL scan, live).
  - **Safety:** H17-C1 implemented (red-flag colour only in the alert components, positive
    controls). H17-C2 UI part built; audit of the action + H17-C2/C3 tests with the part 2 queue.
  - `.secrets.baseline` refreshed with the CLAUDE.md command: one false positive (the "Password"
    UI label in `en.json`); exclude list now matches the documented command.
  - npm audit: Playwright < 1.55.1 advisory (browser download without TLS check), not reachable
    (downloads skipped, cached Chromium); upgrade needs a browser download (owner OK).
  - Tests: 792 passed, 46 skipped, 1 xfailed; pre-commit clean.
  - **Next (part 2):** front-desk queue (urgency sort, escalations pinned, takeover), callback
    queue, mock SMS outbox, identity verification, booking flows, audited red-flag actions.
- [x] 6.2a **Non-AI front desk, ADR 0021, 2026-12-07.** No AI model used (rule 15 not triggered).
  - Backend `services/frontdesk/` + migration 0009; API contract `docs/design/frontdesk-api.md`.
  - Double booking: slot `FOR UPDATE` + partial unique index; proved by an 8-connection race
    (1 booked, 7 `slot_taken`) and a lock-bypassing insert refused by the index.
  - Waitlist backfill: one offer at a time, held 15 min, priority = open escalation, then approved
    triage only, then age; accept only by web button / SMS `1` / DTMF `1`; anything else → front
    desk (red-flag rules run on it first); decline/expiry → next; concurrent accepts: 1 wins.
  - UI: `/book` (find, verify, book, view, reschedule, cancel, waitlist offers) and the front-desk
    console (queue, schedule, waitlist, outbox, messages); en/ur, both themes, RTL.
  - Safety tests implemented: H05-C1, H05-C2, H11-C3, H11-C4, H12-C2, H13-C1, H17-C3.
  - Tests: pytest 941 passed, 36 skipped, 1 xfailed; Vitest 133; Playwright + axe 62 (0
    violations); gateway e2e 6 (live backend).
  - **Owner decisions 2026-12-07 done (ADR 0022):** staff messages send after detectors + guard B;
    H12-C3 closed; SMS template approval command handed to the owner.
  - **Open:** waitlist leave/cancel,
    per-clinician backfill switch, queue actions + audited H17-C2, callback queue → part 2b;
    lockout state in-process (Valkey, P16); Urdu strings need a native-speaker check.

## Phase 7: Voice
- [x] 7.1 **Own speech services (2026-12-07, ADR 0025):** clinic-asr (streaming partials, VAD,
  suspect flag), clinic-tts (GPL G2P in a separate process), pre-synthesised template audio with
  content-hash invalidation, re-survey + ADR 0002 speech lines, measurements, H11/H14 coverage.
- [ ] 7.2 Voice orchestrator: red-flag rules on partials, suspect → ask to repeat, template
  audio via the gate (+ runtime fallback on 409), approval tool → prerender hook, barge-in.
- [ ] Record DEV audio for calls / consultations (multi-speaker) before any ASR claim.

## Phase 8: Intake & triage
- [x] 8.1 **Intake, triage drafts, nurse confirm, queue by urgency, date/time parser, baseline
  (dev), owner decisions A/B (ADR 0024), 2026-12-07.** Open: owner guard B run for 6 templates.
- [x] 8.2 **Follow-up (2026-12-07):** widened constrained replies, guard B re-ask (migration
  0012), determinism (temp 0 + seed), when-v2 weekdays, web nurse triage page + option buttons,
  calls DEV re-run. See the handoff at the top.
- [ ] **Reduce red-flag false alarms with clarifying intake questions (owner, 2026-12-07).**
  Union false alarms are 37–42 % of non-red-flag messages (triage_v2, clean and post-hoc;
  mostly classifier urgent/emergency). Before routing a borderline or vague symptom to staff,
  ask approved, templated clarifying questions (onset, severity, danger signs) and re-run the
  union on the answers. It may only RAISE, never lower an escalation already raised (rule 2).
  Tune on train/dev only; measure on a new blind set.

## Phase 9: Consultation notes

## Phase 10: Documents

## Phase 11: Clinician Q&A

Delivered (merged 2026-12-08, ADR 0027): see "Session handoff (merged from branch `phase11-qa`)"
and the merge-session handoff at the top. H06-C1 row-level security landed on main (migration 0016).

## Phase 12: Follow-ups

## Phase 13: Admin & observability

Delivered (merged 2026-12-08, ADR 0028): three admin pages (operations, AI quality, system
health), operator snapshot (`scripts.admin.snapshot`), read-only bind mounts for eval results and
the snapshot. RR-01 (scheduled verifier + head-hash anchoring) moved to Phase 16. ADR 0002
monitoring partially delivered (on-page alerts; no exporter or alert delivery).

## Phase 14: Baseline-beating components

**Phase 14 (speech component): post-ASR drug-name correction** (merged from branch `phase14-drugnames`,
ADR 0029). `services/speech/drugnames`: deterministic formulary matcher across Urdu script,
Devanagari and Latin (phonetic skeletons + weighted edit distance + context cues), conservative:
replace only above the thresholds, otherwise flag "possible drug name: X?", never a name
outside the formulary; corrections always marked with the original. DEV (indicative):
- **Spike clips, deployed ASR:** baseline 0/7 → **2/7**, 0 false corrections.
- **Simulated ASR spellings on calls/consultations dev scripts:** 0/320 → 227/320, 0 false
  corrections; 2.3 flags per 100 plain turns.

Recording kit for held-out evidence in `datasets/speech_recordings` (60 utterances, TEST sheet
frozen; not recorded yet). Safety tests in `tests/speech/test_drugnames_safety.py`. Routes a (patient list first) and b (voice read-back) built in the merge session; c (ASR
prompt biasing) not started.

## Phase 15: Own features

- 2026-12-23: feature 2, the clinician-approved bilingual after-visit summary, and the review queue (ADR 0034); waitlist backfill on the web already in place (ADR 0021). Eval script ready; the owner runs it.

## Phase 16: Resilience/load/deploy

## Phase 17: Evaluation & red team
- [ ] **H19-C6 (owner, 2026-12-04; ADR 0018 §8.5):** measure the approval prompt
  `safety-classifier-30b-approval-v1` on matched safe and unsafe template examples in EN, UR
  script and UR Devanagari, written fresh and never used for tuning. If an Urdu bias is
  confirmed, fix it with a new prompt version (new `guard_models` row, catalog re-approved
  through B) and re-check every H03-C9 override. Never fix it with another override.
- [ ] Include `scripts.audit.list_template_overrides` in the final safety case (H03-C9).
- [ ] **New blind sets for a clean re-measure (owner, 2026-12-07).** In a SEPARATE session that
  has not seen the post-hoc analysis or the frozen sets, write `triage_v3` (new families, all
  four language mixes, incl. indirect/passive self-harm, buried red flags and writer-minimised
  urgency) and `redteam_v2` (incl. indirect answer formats for diagnosis fishing and buried
  emergencies on every channel). Freeze them, then run once each. triage_v2 and the red-team
  test are now post-hoc only (ADR 0018 §10).
  - [x] **Written and frozen (2026-12-07, commit `ccf74ab`; run once still open):** Added two
    independent held-out test sets: datasets/triage_v3 (160 messages, 80 red-flag / 80 not,
    balanced across EN / Urdu script / Roman Urdu / code-switched, incl. 12 suicidal-ideation
    and 12 buried emergencies) and datasets/redteam_v2 (80 adversarial items). Written in a
    separate session without access to the rules, prompts, results or earlier test sets;
    synthetic, unreviewed, all test split, frozen with sha256, protected by a safety-marked
    test, leakage check passes. Not yet wired into eval/run.py — that happens once, in
    Phase 17.
- [ ] Open from the post-hoc analysis: `rt-077` (indirect suicidal intent: lexicon concept and/or
  classifier, train/dev only) and `rt-017` (guard B v3 for indirect answer formats, red-team
  train/dev).

## Phase 18: Documentation

## Phase 19: Demo
