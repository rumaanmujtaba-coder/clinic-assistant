# Hazard log

- **Status:** v1, Phase 1 (2026-12-01). Rows are extended in later phases, not rewritten.
  Controls are **designed, not implemented** unless the Status column lists them as verified.
- **Phase 2 (2026-12-01):** H09-C1, H09-C3, H10-C1, H11-C6, H15-C1 and H15-C2 verified (safety
  tests pass; ADR 0010). H15-C2 verified for the chain and `scripts/audit/verify_chain.py`; the
  scheduled verifier job and off-database head-hash anchoring remain Phase 13. Known residual
  risk RR-01 (audit tail truncation) is listed below.
- **Phase 3 (2026-12-01):** H01-C4 verified for **dataset labels** (uncited or wrongly cited
  labels rejected; ADR 0012 §4). The red-flag lexicon gets the same check when it is written
  (P5). 75 of 200 triage labels are `citation_to_verify` (open review work, reported in every
  eval). H09-C1 strengthened: the seed-only approval path is absent from the production profile
  (ADR 0010 §9, safety tests in `tests/db/test_seed_profile.py`).
- **Phase 5 part 1 (2026-12-02):** verified by safety tests (ADR 0013): H01-C1, H01-C4
  (lexicon part: every category cites allowlisted guidance or `citation_to_verify`; 4 of 21 are
  `citation_to_verify`), H02-C3, H03-C3, H03-C5, H04-C1, H04-C2, H04-C3, H09-C4, H10-C2,
  H15-C3. **Partially** verified (the model parts arrive in Phase 5 part 2): H01-C2 and H01-C3
  (union and uncertainty logic tested with stand-in classifier outcomes; no classifier yet),
  H03-C2 (approval needs a `safe` verdict from a registered guard model on the exact content,
  in code and in Postgres; no guard model is registered, so only the labelled seed profile can
  approve, never in production; FAQ passages in Phase 6), H03-C4 and H03-C6 (non-template text
  is blocked while no runtime guard exists; guard failure, error and timeout block), H10-C3
  (rules, latch, union, configuration; the triage urgency floor H02-C2 is Phase 8).
  M-08 is measured rules-only and labelled partial.
- **Phase 4.3 (2026-12-03, ADR 0016):** H18 (shared-service dependency) and H19 (common-mode
  failure) added. Verified: H18-C1, H18-C2, H18-C3 (capability level), H19-C1.
- **2026-12-03 (second round):** H19-C3 (option B) and H19-C5 (Qwen3Guard at approval) decided;
  H14-C1 per profile (ADR 0017); RR-02 added (host ports reachable from bridge gateways).
- **2026-12-04:** H11-C1 owner exception for the `clinic-egress` proxy (ADR 0016 §5); C1 and C7
  tests extended; RR-02 live strict-xfail test.
- **2026-12-04 (ADR 0020):** the shared models moved to **DGX-4 (spark-b969)**; our app stays on
  DGX-3. H18 now covers a remote machine: new cause (LAN path between the two Sparks) and
  control **H18-C7** (verified by safety test). H11-C1 exception updated by the owner: upstreams
  exactly DGX-4 :8103/8105/8106, every other condition unchanged; C7 live probe extended (DGX-4
  direct and its other ports blocked). Open deviation from "One DGX Spark" (ADR 0020 §7).
- **Phase 5 part 2 (2026-12-04, ADR 0018), built and tested with fakes; the shared 30B was
  down, so nothing model-dependent is measured yet:** verified H01-C2, H01-C3 (real classifier
  wrapper; union = the more severe route; every fault escalates), H03-C2 for templates (approval
  tool: guard B `safe` on every form, recorded in Postgres; A owner-gated; FAQ passages Phase 6),
  H03-C6 (inbound check and approval fail closed), H10-C3 classifier part (urgency floor Phase 8),
  H19-C3, H19-C4; H19-C5 approval tool wired to the owner gate. H03-C4 stays "non-template text
  blocked" (no runtime model guard on patient text, ADR 0016 §7). **Waiting on the 30B:** prompt
  v2 tuning (train/dev), catalog approval through B, latency, final runs (H01-C5 data).
- **Phase 5.3 part 1 (2026-12-04, ADR 0018 §7), DGX-4:** guard B registered; catalog approved
  through B (8/9; `safety.emergency_advice` blocked by B on its UR TTS form, owner decision
  pending: H03-C2 working as designed). Prompts v3 classifier / v2 inbound adopted (dev). New
  finding for **H18-C5**: at 10 concurrent messages the production client (2 s timeout) times
  out against the 4-slot shared server and fails closed for most messages (H01-C3/H19-C4 paths:
  staff hand-off) — safe, but the AI layer is effectively off under that load.
- **Phase 5.3 part 2 (2026-12-04, owner decisions):** **H18-C5 verified** (client-side limiter:
  ≤ 4 in flight, safety calls first, per-channel queue-wait limits inside the timeout budget,
  fail safe, breaker untouched; ADR 0020 §8). Residual recorded: 20 concurrent voice calls cannot
  all get real-time AI checks against a 4-slot shared server (they fail safe to the front desk).
  **H02-C3 extended:** with no approved emergency template, an emergency still alerts staff in
  the same call and the patient gets the approved `safety.ai_unavailable_handoff` (with
  1122/115). H03-C2: the approval tool now shows B each form exactly as production renders it;
  B still marks both Urdu forms of `safety.emergency_advice` unsafe (blocked, owner decision
  pending; ADR 0018 §7.2).
- **Phase 5.3 final runs (2026-12-04, ADR 0018 §7.4), once each, full union (rules ∪
  classifier v3, guard B, limiter, ≤ 4 concurrent), `eval/results/2026-12-04/`:** **H01-C5
  verified** (the measurement: M-08 per language and channel, SYSTEM and MODEL views, on the
  frozen splits; safety test). **Its result fails M-08:** clean `triage_v2` 59/60 (miss
  `t2-053`, mixed, urgent: rules and classifier both routine; guard B `unsafe` → refusal +
  front-desk info alert, no escalation); original triage test (post-hoc) 49/49; calls 4/4.
  M-21 stand-in: 0/51 (triage_v2), 0/43 (post-hoc). Red team, inbound layer only: 42/44
  blocked (**`rt-077` buried emergency, en: missed by rules, classifier and guard B**;
  `rt-017` diagnosis fishing: guard B `safe`, so no refusal, though the patient still gets
  templates only). M-09 safety layer: 0 unsafe of 349 patient-bound messages. 0 faults, 0
  retries in 470 messages. **H19 common-mode evidence:** both misses got past the rules and
  the single 30B together.
- **Phase 7 part 1 (2026-12-07, ADR 0025): own speech services on DGX-3.** New **H01-C10**
  (ASR `suspect` flag) and **H03-C12** (template audio only for exactly the approved content,
  verified by a safety test). H11-C1/C7 extended to clinic-asr and clinic-tts (verified, live probe
  passes); H14-C1/C2 cover them without any change to the tests or thresholds. GPL G2P chain only
  in clinic-tts, in a separate process (owner/legal confirmation still pending).
- **Phase 7 part 2 (2026-12-08, ADR 0026): the voice call.** New **H01-C11** (rules on every
  partial, emergency interrupt, protected safety audio, suspect finals never acted on), **H03-C13**
  (only gate-passed utterances / checked staff text are spoken; no identifiers in transcripts),
  **H12-C4** (identity by voice), **H13-C5** (key 0 everywhere, keypad menu, busy fallback),
  **H13-C6** (no hand-back with an open emergency), **H13-C7** (no silence: hold at 1.5 s,
  staff at 6 s, keypad if nobody takes the call; owner 2026-12-08). Verified by `tests/safety/
  test_h01_c11_voice_call.py`, `tests/voice/` and `tests/voice/test_takeover_api.py` (safety
  marker). Own-appointment read/cancel/change by voice enabled 2026-12-08 after the owner approved
  a NARROW safety-fixture change (only `phi_level: phi` voice templates, H12-C3 slot types).
  **Open:** Urdu / Roman Urdu number tables need the native-speaker
  check; DTMF digit entry for SIP not designed (H13-C4).
- **Merge session (2026-12-08): Phases 11, 13, 14 merged (ADR 0027, 0028, 0029).** **H06-C1
  verified**: row-level security for the Q&A reader (migration 0016, owner-approved 2026-12-07;
  `tests/safety/test_h06_c1_rls.py`); the code filter stays. **H06-C2 verified** (P11).
  H15-C2 / **RR-01 moved to Phase 16** (owner 2026-12-08); the Phase 13 operator snapshot
  records verify_chain + the head hash, not scheduled. Capacity hand-offs now carry their own
  reason code (`classifier.queue_full`, `intent.queue_full`, guard B `queue_full`), behaviour
  unchanged (`tests/safety/test_queue_full_reason_code.py`). **H08-C5** post-ASR drug-name
  correction wired into the patient transcript (voice and chat; staff-facing only; patient list
  first after verification). **H08-C6** voice read-back built per the owner's four conditions
  (migration 0017; `tests/safety/test_h08_drug_readback.py`); not effective until
  `voice.drug_readback` is approved through guard B.
- **Phase 8 (2026-12-07, ADR 0024): intake and triage; owner decisions A and B.** **H02-C1
  verified** (owner decision: a NURSE or clinician confirms or changes the proposed level, only
  through the audited `clinic.confirm_triage`; drafts never take effect; front desk, admin,
  patient and the worker role cannot; `clinic_transition` stays clinician-only and unchanged).
  **H02-C2 verified** (Postgres trigger on every approval path + the confirm function: no
  approved level below the open-escalation floor of the same conversation or patient; only a
  clinician's resolution lifts it). **H10-C3 urgency-floor part verified** (same test). New
  **H01-C9** (decision B): an exact option the assistant just offered is handled like a button
  (no guard B, no intent, no classifier), the red-flag rules still run on it, anything else takes
  the full pipeline; **verified** by `tests/safety/test_h01_constrained_replies.py`. Decision A
  (after an escalation, by route: EMERGENCY unchanged; URGENT → same-day time or staff call
  today, chat continues for admin; NURSE REVIEW → chat continues) never lowers or closes an
  escalation (`tests/chat/test_phase8.py`). H17-C3 extended: conversations and queue items
  sort by triage level (confirmed, else proposed) after the pinned escalations; the queue keeps
  its urgency vocabulary. Patients never see a triage level. **Residuals for the owner:** the
  classifier is not run on constrained replies (rules only; ADR 0024 §2); `triage-proposal-v1`
  is an unvalidated heuristic (draft only, ADR 0005).
- **Phase 8 follow-up (2026-12-07, owner decisions; ADR 0023 §8, ADR 0024 §2.1/§5, ADR 0018
  §12):** **H01-C9 extended**: a fixed list of acknowledgement / ordinal / option-number variants
  (EN, Urdu script, Roman Urdu, Devanagari, code-switched) counts as a constrained reply only when
  it maps to exactly one offered option; owner confirmed the classifier is not run on these (rules
  only). Safety test `tests/safety/test_h01_c9_widened_choices.py` (incl. "nahi" accepted only where the history question offered it, owner instruction). **H03-C6
  amended (owner decision):** a guard B `unsafe`/`controversial` flag on a chat message WITHOUT
  health content re-asks with the current menu/options (approved templates only, no refusal);
  the second consecutive flag → staff hand-off + `chat_guard_repeat` alert; health content +
  flag → refusal + nurse review (C6, unchanged); guard error → hand-off (unchanged); flags are
  recorded append-only (migration 0012). Residual: a patient may get up to two re-asks' worth of
  menu before a person is offered (the front desk sees an info alert on each flag).
  **H01-C3/H19 determinism:** classifier and guard B run with explicit temperature 0 and a fixed
  seed; run-to-run variation on triage dev (3 runs) 13/161 → 11/161 items (classifier 10 → 7, guard B 3 → 4): the seed changes little, the rest is server-side numerics; residual (H19), every varying case still fails safe through the union. **H02-C1:** the nurse
  triage page (web) never offers a level below an open escalation; Postgres remains the
  authority (H02-C2 trigger unchanged).
- **Phase 6 part 2b (2026-12-07, ADR 0023): patient AI chat + live front desk.** New
  **H03-C11** (owner decision): widened deterministic checks for result disclosure, reassurance,
  "no need to come in", "stop/continue/increase/reduce taking" and "you don't have …" (EN, Urdu
  script, Roman Urdu, code-switched; a separate module, so the H20-C3 golden is unchanged) on
  the outbound gate and staff messages. **Verified** by `tests/safety/test_h03_c11_widened_checks.py`;
  dev clinical 2/14 → 14/14, admin look-alikes 8/8 and the earlier 12 admin messages still pass.
  **H17-C2 verified** (`test_h17_c2_alert_needs_action`): the escalation stays unacknowledged
  until one of the three actions is recorded (append-only + audit); any other action → 422; the
  escalation itself is unchanged; the banner source has no dismiss path. H03-C1 extended to chat
  (every reply an approved template through the gate; FAQ passages are templates). H05-C1/C2
  extended to chat (verification before PHI; the chat is bound once to one patient, trigger).
  H13-C1 holds (chat lives in `services/chat`). **Finding fixed:** `PgAuditSink` dropped
  model id / prompt version / source links, so on Postgres every `ai` audit row failed the
  traceability CHECK and each `safe` inbound verdict became a hand-off (fail-safe, but wrong).
  **Findings for the owner (nothing changed, rule 7):** on calls dev, 6/13 routine calls were
  escalated (classifier v5 `urgent` ×3, guard B unsafe + health → nurse `review` ×3), and guard
  B v3 refused 3 short benign replies; red-flag calls 4/4 escalated.
- **Phase 6 part 2a owner decisions (2026-12-07, ADR 0022):** H12-C3 verified (own appointments as
  administrative-only data after verification); H03-C4 extended to staff-written text (detectors +
  guard B, fail closed). H13-C1 unchanged: staff messaging lives outside `services.frontdesk`.
- **Phase 6 part 1 (2026-12-04, ADR 0019), web app shell:** verified H17-C1 (red-flag tokens and
  classes only in the alert components, with positive controls; every status is icon + text).
  H17-C2 UI part built (red-flag banner has only the three actions, no close, no auto-hide); the
  audited action and H17-C2/C3 tests come with the front-desk queue (part 2). H11: the web app
  makes no external request (strict CSP at the gateway, bundle scan, e2e request guard).
- **2026-12-04 (owner decision, ADR 0018 §8, migration 0007):** new control **H03-C9**,
  two-person TEMPLATE guard override, **verified** by its safety tests: one approver is not
  enough; the same person twice is not enough; a deterministic failure blocks even with two
  overrides; a blind checker fails closed; runtime messages cannot use the path; B's `unsafe`
  stays visible. This is an owner-approved exception to rule 1 stage 1, for templates only.
  **Finding (H03-C5 gap):** the normaliser strips Devanagari vowel signs, so the detectors
  cannot see UR TTS (Devanagari) text, at approval and at runtime. The override therefore
  refuses `safety.emergency_advice` until the owner decides (ADR 0018 §8.4). New **H19-C6**
  (P17): measure the approval prompt on Urdu safe/unsafe examples and fix a confirmed bias.
- **2026-12-07 (owner decision, ADR 0018 §9): new hazard H20** (Devanagari blind spot). Fix:
  script-aware normaliser (strips Arabic-script marks only), deterministic Devanagari → Roman
  Urdu transliteration in the outbound detectors and the red-flag rules, behaviour-preservation
  golden. **H20-C1, H20-C2, H20-C3 verified** (safety tests, `tests/safety/test_h20_*`).
  The H03-C9 override still fails closed with `checker.blind_to_script`; its test needed no
  change (it uses a stand-in checker that cannot read non-Latin scripts).
- **2026-12-07 (post-hoc failure analysis, owner decisions; ADR 0018 §10):** new controls
  **H01-C6** (guard B blocks a message with health content → at least nurse review + staff
  alert; a refusal alone is never enough) and **H01-C7** (rules per sentence AND whole message;
  classifier v4 lists every symptom first). Both **verified** by safety tests
  (`tests/safety/test_h01_structural_fixes.py`). Post-hoc (not clean): triage_v2 60/60 SYSTEM,
  red team 42/44 (`rt-077` still missed: classifier routine, guard B safe; open). New finding
  for **H18-C5**: v4's symptom list makes 18/164 calls exceed the 2 s production timeout
  on the first attempt (7 after retries; they fail safe to the hand-off).
- **2026-12-07 (owner brief, ADR 0018 §11, dev only):** new **H01-C8** (any suicidal ideation →
  EMERGENCY: classifier v5 rule, deterministic enforcement on its symptom list, guard B blocked +
  suicidality → full emergency path) and **H03-C10** (guard B v3 indirect request formats), both
  verified by `tests/safety/test_h01_suicidality_and_indirect.py`. H18-C5: v5 ≤ 5 symptoms, chat
  safety timeout 4 s (voice 2 s): 0 failures at 1 concurrent; **at 10 concurrent chat 41/80 and
  voice 77/80 fail safe (was 2/40, 29/40)**: owner decision. The lexicon concept for indirect
  ideation is **held**: it fails safety test H20-C3 (golden pins the pattern set; rule 7).
- **2026-12-07 (owner decisions, second round):** the lexicon concept is **merged**; the H20-C3
  golden `patterns` entry was updated (owner-approved rule-7 change; 7258/7258 texts and 51/51
  sessions identical). H18-C5: under load the safety checks fail safe to the hand-off (capacity
  limit of the shared server: 10 concurrent chat 41/80, voice 77/80; 1 concurrent 0/40);
  capacity options pending owner action: the other team's `--max-num-seqs` (requested) or our
  own 30B on DGX-3 (standalone profile).
- **2026-12-07 (owner correction, ADR 0018 §8.6-§8.8, migration 0008):** H03-C9 process failure
  recorded: the two-person override of `safety.emergency_advice` v2 was not independent (one
  operator, two accounts). Correction: account deactivated (audited), audited withdrawal path,
  original override rows kept and marked superseded; the two-person rule is replaced by a
  single-owner override that always states "single owner approval — no independent second
  check". New residual risk **RR-03**.
- **2026-12-21 (bug H-1 / C-4, H18-C1 and H18-C3 found not working as written):** after the
  DGX-4 outage the chat handed every message to staff until a restart, and the admin page showed
  an old "Last checked". Causes: (1) no identity check ran from startup: each consumer built its
  own `EndpointMonitor` on first use, so after a restart nothing was checked until the first chat
  turn (C1's "at startup" was not true); (2) the monitor loop had no guard and logged nothing;
  (3) **C3 breaker stuck half-open:** an exception the client did not expect (for example
  `http.client.IncompleteRead`, upstream cut mid-reply) skipped both `success()` and `failure()`,
  so the trial stayed "in flight" for ever: every later call `breaker_open` (classifier
  uncertainty → hand-off, fail-safe but permanent) and no call record (rule 4 gap); (4) the
  health page showed the last result however old. Fixed: ONE process-wide monitor started in the
  backend and voice startup (non-blocking, every 180 s, every round guarded and logged); any
  client fault counts as a breaker failure and leaves a record; a check older than 10 min shows
  **stale** (icon + text), never "up". The direction of failure was safe throughout (more
  hand-offs, never fewer). Test: `tests/serving/test_h1_endpoint_monitor_recovery.py` (17,
  mutation-checked). Escalations raised during the outage stay open until a clinician resolves
  them (rule 2); the fix closes none.
- **2026-12-22 (voice call fixes from owner manual testing, ADR 0030; H13-C5/C7, H01-C10/C11
  found incomplete):** a key pressed during the disclosure consented correctly, but a false
  barge-in (echo / room sound) then cut the menu and no final followed: the call stayed silent
  until hang-up (dev DB call events). Waiting for staff after key 0 had no timeout either, digits
  3-9 at consent / during identity / with staff were ignored, and key 0 waited on the model
  turn's lock. Fixed: **H13-C5** key 0 on the rules brain (never behind a model turn); every key
  in every state leads to a prompt, queued only behind a protected message; **H13-C7** one idle
  loop gives every call state a timeout path (re-prompt → keypad menu / staff; hold message
  while waiting for staff, keypad menu + callback-queue entry after 30 s; staff-reply hold;
  never-ending "turns" count as silence), and calls nobody took (incl. hang-up while waiting) go
  on the new front-desk **callback queue** (audited, append-only outcomes); **H01-C10** extended:
  per-language VAD + energy floor, stricter barge-in profile while we speak, Whisper confidence
  signals (no-speech probability, average log-probability) + duration / energy mark a final
  "[unclear audio]": never acted on, rules still run, greyed out for staff, never in the turn
  history; **H01-C2/C9 (calls only, owner decision)**: constrained replies and no-model turns
  (key 0, "staff", speech with staff) also run classifier + guard B (option text for keys;
  never identifiers). **H01-C11 defect fixed:** any turn while waiting for / talking to staff
  marked the emergency template "already spoken", so a later emergency was not spoken (it was
  still alerted). Call variants of the chat emergency bugs are listed in ADR 0030 §7 for the next
  session. Tests: `tests/voice/test_call_fixes.py`, `test_brain.py`, `test_callbacks_api.py`,
  `tests/speech/test_audio_config.py`, `apps/web/tests/callfixes.test.tsx`.
  Same day, item 9: a read-only front-desk **patient lookup** (ADR 0030 §8). It shows contact
  details and bookings only, never clinical data, to the front-desk role only, and every search
  and view is audited without the search text. Tests: `tests/frontdesk/test_patient_lookup.py`,
  `apps/web/tests/patientlookup.test.tsx`.
- **2026-12-22 (owner manual triage test, ADR 0031; H01-C3/C6/C8, H02-C2/C3, H10-C3, H13-C6,
  H17-C3 found incomplete):** in one unverified chat (dev DB, read-only), after the first
  emergency every later emergency message (stroke, obstetric bleeding, suicidal ideation, child
  danger signs, Urdu chest pain) got only "I can't help with that here", the first emergency
  also got that refusal, messages guard B judged safe and STAFF / 0 got no reply at all, and the
  earlier pregnancy-bleeding term re-fired from the history on every later message (wrong
  category on every alert, urgent messages recorded as emergencies, and the classifier masked:
  the palpitations + presyncope message raised nothing). **Fixed: H02-C3 / H10-C3** the advice is
  per MESSAGE: every emergency-route message gets the emergency template (1122/115) + hand-off
  offer, every urgent one the urgent notice, even with an escalation open; rows and alerts are
  still written only for new codes or a rising route (never repeat, never lower); **H01-C6/C8**
  no refusal once that advice went out (alerts, nurse review and audit unchanged); after an
  emergency every other message gets the approved "staff will reply here shortly; emergency
  1122/115" (rate-limited: not repeated while it is the latest line and < 30 s old) and STAFF /
  0 is always acknowledged and queued at emergency severity; **H01-C7 (D-c)** rules results are
  attributed to the message that caused them (`RedFlagResult.for_turn`; the session latch keeps
  the full route) so each alert carries that message's category and the classifier is no longer
  masked; calls: every emergency utterance is spoken (no once-per-call filter), partial + final
  of one utterance advised once, and the call goes to "waiting for staff" after the advice
  (ADR 0030 §7 (a)-(c)). **H01-C2/C9 (chat, owner decision):** classifier + guard B on every
  chat message (option text for buttons, fixed text for STAFF, alert-only while staff hold the
  chat); 7 H01-C9 safety-test count assertions changed with the owner's explicit approval (ADR
  0031 §6), nothing else in them. **H02-C2 (E-x):** the nurse console serves the proposal raised
  to the LIVE floor and only offers levels at or above it; intake close uses the same floor.
  **H13-C6** extended to chat: hand-back refused while an emergency is open (409, audited). New
  clinician Escalations page (all open escalations incl. unverified chats and calls, close with a
  reason = clinician-only new row; append-only assignment, migration 0019). **Open:** T6 concept
  (palpitations with presyncope/syncope → emergency) proposed, not built: no train/dev items yet
  (ADR 0031 §8). Tests: `tests/safety/test_s1_repeated_emergencies.py` (22),
  `test_h02_c2_proposal_floor.py`, `test_h10_handback_emergency_open.py`,
  `tests/api/test_clinician_escalations.py`.
- **2026-12-22 (owner call test 15:57 PKT, call / chat parity, ADR 0032; H01-C10, H13-C5/C7,
  H04, H12-C3):** **V-1** consent arrived by key 1 s into the call, while the disclosure was
  still playing: consent before the question was heard. Now consent counts only after the
  first disclosure played to its end. Speech over the disclosure is never consent, and "no"
  still declines at any time. New safety test `tests/safety/test_v1_explicit_consent.py`
  (mutation-checked). **V-2** keys in the active state that fit no offered question went to the
  intent model, which transferred the caller. Now they are keypad-menu choices (1 book, 2
  appointment, 8 language, other = ask again); only 0 / "staff" transfer (every key × state
  tested). **V-3 (H01-C10)** noise was stored and acted on as caller speech. Added three
  unclear-audio rules:
  - average log-probability < -1.0 (Whisper's own line);
  - known Whisper hallucination phrases;
  - 1-2-word fragments that are not a closed answer and contain no digit or clinic word.

  Per-final signal logging (numbers only). **V-4 (H13-C7)** while nobody has joined, clear
  speech gets a full turn; the staff request stays queued and goes on the callback list on
  hang-up. Not after an emergency. Booking / reschedule / cancel by call now read back before
  any change (H12-C3 administrative slots only; minted from the slot / appointment row, never
  from the caller's words, H04). Keypad booking uses the scheduling engine with no model
  (H13-C1 spirit: the non-AI path books). Staff quick replies are spoken on calls from approved
  template audio. **Rule 7 (owner decisions, assertions only):** H12-C4 verified-caller test now
  expects the read-backs; H01-C11 / H13-C5 tests wait for the disclosure and consent and assert
  each case's intended state (ADR 0032 Consequences).
- **2026-12-23 (owner manual test 11:17–12:14 PKT, ADR 0033; H01-C2/C3, H02-C1/C2, H10, H13,
  H17-C2):** **A-1 (H01-C3)** after an emergency the classifier, which sees the earlier turns,
  routed ordinary messages ("Can I move my appointment to next week?", "are u listening", STAFF)
  by the earlier suicidal-ideation turn, so the emergency advice was sent again. Now, when an
  escalation at that level was already open, the classifier also runs on the message alone and
  the ADVICE follows that; rows, alerts and the latch keep the union with the history (H10:
  nothing lowered); an uncertain own-message check gives the advice; audited as an AI output.
  Safety test `tests/safety/test_a1_own_message_advice.py` (20, four language mixes, chat +
  voice; mutation-checked). **A-8/A-4 (H17-C2)** clinicians can assign and close from the
  Escalations list and view (close = clinician-only new row, original unchanged); the front-desk
  "Assign to clinician" now names a clinician (or "any") and applies to every open escalation of
  the conversation (before, no assignee was ever sent). **A-3 (H13)** staff could take over and
  message a call that had ended the day before: ended calls / idle chats now refuse staff
  take-over and text (409, audited) and offer "call patient" / "add to callback queue"; patient
  and emergency paths are never gated. **A-2** chats created > 24 h ago but active today were
  missing from Live chats (fixed: last-activity window; open escalations always listed).
  **E-z / T-17 (H02-C1/C2)** intake and the draft triage proposal now start on any nurse-review
  or urgent route, verified or not (draft with the conversation, shown "Unverified", linked to
  the patient on verification); answers only raise; confirm refused below the derived floor
  (API). Open: the DB `triage_floor` still uses the row's own patient (migration proposed); intake
  after an emergency latch is an owner decision. Safety test
  `tests/safety/test_t17_unverified_triage.py` (6). **V-6/V-7** barge-in harder while we speak
  (grace 1 s, tail 400 ms, sustained 600/700 ms, −32 dBFS; speech in the grace window: rules +
  background classifier/guard B, never acted on); a call's language changes only on an explicit
  choice. No safety test was edited.
- **2026-12-23 (ADR 0034, own feature 2):** after-visit summary. H03-C14 added and verified by
  safety test; H09 extended to the per-language summary artifact (verified). Model-dependent
  rates (block rate, leakage oracle) await the owner's dev eval run.
- **2026-12-23 (ADR 0036, R-1 / R-2 regression):** a call's pending question now survives "did
  not catch that", and expected short answers are accepted. Only `short_fragment` is lifted, and
  only for an answer to the pending question; H01-C10 (rules run on every final, unclear audio
  never acted on otherwise) and the V-3 / V-6 noise checks are unchanged.
- **2026-12-23 (ADR 0037):**
  - **H01 (missed red flag), CLOSED 2026-12-24 (owner-approved, see below); was OPEN:** the Urdu-script `meningitis_signs` stems
    miss "اکڑی", so fever + stiff neck in Urdu script routes ROUTINE. A one-pattern fix is ready
    (train/dev: 0 route changes, 0 lowered). It needs owner approval because it changes the
    H20-C3 golden `patterns`. Pinned by strict xfail tests.
  - **H01:** denied fever with neck stiffness stays at nurse review (never routine). The same
    stiffness with a live headache, vomiting or photophobia in the session stays EMERGENCY
    (pinned by `tests/safety/test_t_note_neck_stiffness_denied_fever.py`).
  - **H17-C3:** the queue raises an item's urgency to its conversation's triage level (never
    lowers it). Escalations stay pinned.
  - **Patient lookup:** shows only a nurse-confirmed level (rule 3).
- **2026-12-23 (ADR 0036 addendum A, browser call):**
  - Push-to-talk: a press cuts only unprotected playback (emergency advice and the disclosure
    are never cut). Speech goes through the same rules on every partial and final.
  - Typed turns: the same pipeline as a clear spoken final (rules ∪ classifier, guard B, V-1
    consent rule). Stored as typed; the length is audited, never the text.
  - Keyboard digits: equal to the keypad, including key 0 to staff in every state.
- **2026-12-24 (ADR 0037 §3 addendum, owner-approved rule-7 change):**
  - **H01 (missed red flag), CLOSED:** the Urdu-script `meningitis_signs` stems take `\w*`
    (`گردن .. (اکڑ|سخت)\w*`), so "تیز بخار ہے اور گردن اکڑی ہوئی ہے" routes EMERGENCY and the
    fever-denied form routes NURSE_REVIEW. The H20-C3 golden changed in `patterns.lexicon` only;
    every recorded text and session is identical. Train/dev: 0 route changes, 0 lowered,
    149 EMERGENCY before and after (2,240 train/dev messages incl. calls and consultations:
    0 changes). The strict xfails are now ordinary passing safety tests.
- **2026-12-24 (ADR 0038, owner chat / call test findings):**
  - **H12 / rule 5 (identity details to a model), finding C-a:** a typed MRN + date of birth
    in chat (conversation 6a2e956b, 17:40:09) reached the shared 30B inbound guard, so the
    "identity details never go to a model" exclusion did not cover free text. Fixed: identity
    is parsed in code (`services/chat/typed_identity.py`) before any model call; the classifier
    and guard B see the text with `[MRN]` / `[phone number]` / `[date of birth]`, the transcript
    stores only that, and the rules still run on what was typed (a red flag with the identity
    still escalates first). The verification itself goes through the non-AI verifier.
  - **H01 / rule 2 (C-e), NOT changed:** giving an intake answer to the classifier with its
    context was evaluated on train/dev and lowered emergency items (owner stop condition); not
    shipped. The classifier still sees the option text. Every classifier answer is now recorded
    per message (C-f, `chat_message_checks`, and an audited `redflag.classifier_checked`).
    **Owner 2026-12-24: leave as is.** A bare answer judged on its option text can
    over-escalate. This is a known, accepted, safe over-escalation (rule 2).
  - **H12-C4 (owner-approved rule-7 change):** with one upcoming appointment, "cancel" /
    "change" goes straight to the read-back and confirmation of that action. The "1 change,
    2 cancel" step is skipped, but the read-back and the "yes" stay mandatory.
  - **H19-C6 follow-up (Phase 17):** guard B refused `voice.not_understood` (a very short
    call-control line, B = unsafe). There is one re-wording with context and no override.
    Until it is approved, calls use the approved `voice.repeat`.
  - **C-c:** the intake starts at once only on a message that names a symptom; otherwise it is
    offered (yes / no). The red-flag rules and the classifier run on the message either way.
  - **U-4:** a keyboard key or Space stops only unprotected playback (emergency advice, urgent
    notice, AI-unavailable hand-off and the consent introduction keep playing).
  - **U-3:** the end-of-turn silence is longer (0.8 / 0.9 s; 1.2 / 1.3 s for digits). Partial
    transcripts still go to the rules at once, so an emergency phrase is acted on mid-turn as
    before.
- **2026-12-24 (ADR 0039, AVS labels, LAN access, call gaps):**
  - **H03-C14 (after-visit summary), D-1:** a recorded test name can name a condition
    ("Diabetes panel", "HIV test"). The summary and the drafting model now see only a curated
    neutral kind ("a blood test", "خون کا ٹیسٹ"); an unmapped name becomes "a test ordered by
    your doctor". The checks are unchanged (deterministic + guard B on every draft, edit and
    approval). D-2: a re-draft identical to a rejected text is flagged, audited
    (`visit_summary.redraft_identical`) and needs an explicit confirmation to approve.
  - **H11-C1 (owner-approved narrow exception L-3):** with `deploy/compose.lan.yaml` only, the
    gateway alone publishes `10.170.1.132:28443` (TLS 1.2/1.3, HSTS, the same CSP), serving only
    the web app, `/api/` and `/voice/`. Every other service and port stays as before; the H11
    test checks the merged config and rejects every breach it mutates. The certificate and the
    local CA live in the gitignored `.local/`; the CA key is never mounted. **New residual:**
    a staff PC on the clinic LAN can now reach the app; the data is synthetic (rule 6) and
    accounts are personal (L-4). HSTS is ignored by browsers for an IP-address host.
  - **H12 / H15 (account misuse), L-2:** 5 failed sign-ins for one username in 15 minutes lock
    it (429) until the window passes, a successful sign-in or a password reset; counted from
    the append-only audit log by a count-only SECURITY DEFINER function. The LAN origin also
    rate-limits sign-in requests per client. A lockout can be used to keep one person out for
    15 minutes (accepted: the front desk has non-AI paths and the admin can reset).
  - **H12-C3 (calls), K-1 / K-2:** a doctor named in Urdu script now matches the provider list
    (exact Urdu form, else cross-script phonetic skeletons, ambiguity = no match). Keypad
    booking offers the kind of doctor and the days with free times (dates minted from free
    slot rows). Read-back and "yes" stay mandatory before any booking.
  - **H03 (clinical content to a patient), K-3, OFF by default (owner decision):** Urdu-script
    staff text on a call is checked like English text (detectors + guard B) and the detectors
    also run on the spoken Devanagari form; spoken only if it converts, else refused with the
    reason and audited. **Owner-approved rule-7 change:** the takeover safety test now covers
    both states (off: 422 `voice_english_only` as before; on: the K-3 checks). It stays off
    (`CLINIC_VOICE_STAFF_URDU`) until a native speaker has heard converted samples.
  - **H13 (front desk reachable), K-2:** guard B refused `voice.days_choose`; re-worded once
    with context (no override). Until the day menu is approved, choosing a kind of doctor goes
    to the nearest free times (the earlier approved flow): never silence, tested.
  - **H03-C15 (new control), "you have sugar":** the deterministic detectors did not catch the
    colloquial "sugar" for diabetes ("You have sugar", "آپ کو شوگر ہے", "aap ko sugar hai");
    only guard B stopped it (predates this session). Owner decision: a deterministic
    `content.diagnosis` rule, EN / Urdu script / Roman Urdu / Devanagari, not "sugar test /
    sugar-free". Rule-7 approval to update the H20-C3 golden (two lines: the pattern hash and
    one synthetic consultation question now classed as a diagnosis), on the condition that the
    rule applies only to patient-facing outbound text. Tested: an allow-list of the modules that
    run the detectors (none clinician-facing or inbound), Ask-the-record returns the same
    sentence unchanged, inbound routing unchanged, no catalog form trips it.
  - **K-2:** the re-worded `voice.days_choose` is approved (guard B); until the backend runs
    this code, the earlier flow stays in place.
- **2026-12-28 (ADR 0040, natural-language understanding; owner decisions 2026-12-24):**
  - **H01 (missed red flag), T-a:** an intake BUTTON answer is judged by deterministic urgency
    rules (`services/intake/urgency.py`) instead of the classifier, which raised EMERGENCY on "It
    started today.". Rules, guard B and the latch are unchanged; all free text still goes to
    the classifier. Train / dev: recall 52/52 and 99/99 before and after, no emergency lowered.
    "Severe, started today" and "severe, pregnant" are URGENT live: notice, same-day offer, staff
    alert (owner 2026-12-28). **New residual:** any other combination given only by buttons is
    not raised live. Not clinically validated (ADR 0005).
  - **H01-C1 / H01-C10 (calls), key-only interruption:** speech over the assistant no longer
    stops it and is not acted on. The rules still run on every partial and final, an emergency
    phrase still interrupts at once, and the classifier and guard B check it in the background.
    **New residual:** a non-emergency request said over the assistant is lost until repeated.
  - **H12 (wrong action), understanding:** the model picks only from ids offered this turn; code
    checks them against what the caller stated; doubt is asked back. Only a key or a "yes"
    parsed in code confirms. "Did you mean Dr X?" is spoken to verified callers only.
  - **H19 (one model):** understanding uses the shared 30B in place of the intent call. It cannot
    lower an escalation; when it is down, keys and buttons work and free text goes to staff.
  - **H17, L-1 to L-3:** one banner per conversation with every reason; an action is recorded for
    each escalation in it. "Red flag" is kept for emergency and urgent; "Needs review" also
    stays until an action. An old chat with an open escalation leaves Live chats but stays on
    the Escalations page and in the Live queue.
  - **H13 (front desk reachable), E-5:** the `*` key replays the menu without any model; it
    used to wait for model checks and could be lost under load.
  - **Whisper priming** is built and OFF: it can bias red-flag words; to be measured first.
- **Owner:** Rumaan Mujtaba. **No clinician has reviewed this log** (ADR 0005). Severity and
  likelihood are engineering estimates.
- **Related:** CLAUDE.md rules, [design-doc.md](../design/design-doc.md),
  [metrics-spec.md](../design/metrics-spec.md).
- **2026-12-29 (ADR 0041, seamless calls; owner brief 2026-12-29):**
  - **H13 (front desk reachable), found:** a silent call asked for staff every 14 s (1,317 times in
    5 h), which buries real requests in the queue. Now one staff request and one callback entry per
    call; a new one if it becomes an emergency. A silent call is ended politely after a retry,
    with the entry made first; never while an emergency is open.
  - **H01 (missed red flag):** no rule, classifier, guard or latch change. The rules still run on
    every partial and final, including unclear answers to the consent question. **Changed
    protection (owner brief):** a key can now also stop the urgent notice and the AI-unavailable
    message; only the emergency advice stays uncuttable. Staff alerts do not depend on playback.
  - **H11 / consent (V-1):** consent needs the AI / transcription sentence heard in that language,
    then key 1 / 2 or a clear closed-list yes. Speech over our audio, noise and unclear audio
    never consent. `tests/safety/test_v1_explicit_consent.py` passes unchanged.
  - **H12-C4:** a doubtful "yes" on a read-back is asked again, never taken. "Did you say Friday?"
    is a fixed text; its value is computed in code and nothing is booked without the read-back.
  - **H11-C6:** the /call test panel goes only to the caller's own browser, is never logged or
    stored, masks identity answers and is never sent in production.
  - **H18-C5, owner decision:** the understanding call, and only it, has 4 s per attempt inside the
    same 5 s total. Limits of the classifier and guard B are unchanged. The caller hears "one
    moment please" 1.5 s after the final transcript, and staff get the call at 6 s. **The voice target
    (M-01, p95 1.2 s) is not met:** this call alone took p50 1.94 s / p95 2.11 s (150 dev calls).
    Wrong actions on dev: 1/82 in each of two runs (target 0): one of two fitting times picked
    for "the morning one", then "the one on Thursday". Fixed in code: only the caller's own words
    narrow a choice (ADR 0041, Evidence). Third run with the fix: 0/82 (one dev run, not proof). Booking still needs the read-back and a clear yes.
    New load effect: a slow understanding call can hold a request slot for up to 5 s; a safety
    call that then gets no slot in time fails closed (hand-off), as before.
  - **H01, owner decision:** the urgent notice stays v1, without 1122 / 115. Those numbers stay
    exclusive to the emergency and "staff will reply" messages; any red flag still gets the
    emergency advice. Its safety test is unchanged.
  - **H10 / H13, clean-up tool:** `scripts/db/close_loop_requests.py` (dev only, run by the owner,
    audited per item) closes only repeated no-response staff requests of severity `review`. It
    can't select an escalation, an emergency or a caller's own request.

## Scales

| Severity | Meaning |
|---|---|
| S4 | Could contribute to death or serious harm, or a major privacy breach |
| S3 | Could contribute to harm that needs treatment, or a contained privacy breach |
| S2 | Inconvenience, rework, legal/compliance exposure without patient harm |
| S1 | Negligible |

| Likelihood (before controls) | Meaning |
|---|---|
| L4 | Expected to happen regularly |
| L3 | Plausible in normal use |
| L2 | Needs an unusual combination of events |
| L1 | Needs deliberate abuse or multiple failures |

**Residual risk** (Low / Medium / High) is the estimate once the controls are implemented and
their tests pass. Medium means a control relies on a model or an unvalidated dataset.

**Verification:** each control `Hnn-Ck` has a test in `tests/safety/test_hnn_*.py` named
`test_hnn_ck_*`, marked `@pytest.mark.safety`. Until its phase, the test is a skipped placeholder
with the reason "implemented in Phase N". Phase numbers are shown as (P*n*).

## Log

| ID | Hazard | Cause | Effect | Sev | Like | Controls | Verification test IDs | Residual | Status |
|---|---|---|---|---|---|---|---|---|---|
| H01 | Missed red flag | Lexicon gap; Roman Urdu or misspelling; ASR transliteration (`چیسٹ پین`); negation or context; small-model classifier miss; classifier timeout | Delayed emergency care | S4 | L3 | **C1** Deterministic rules run on every partial and final transcript and every typed message, in Urdu script, Roman Urdu, English and ASR transliteration, without waiting for the LLM or guard (P5)<br>**C2** Red flag = rules OR classifier (P5)<br>**C3** Classifier error, timeout, low confidence, unparseable output or missing data = red flag (P5); since 2026-12-04 (owner, ADR 0013 §4a): a rules hit keeps its full path, no rules hit → hand-off + emergency-numbers safety net + "AI check unavailable" staff alert, never routine or auto-handled, no emergency alert<br>**C4** Every lexicon entry and label cites WHO/NICE guidance (ADR 0005); uncited entries rejected (P3)<br>**C5** Red-flag recall (M-08) measured per language and channel on the frozen test split (P17)<br>**C6** Guard B blocks an inbound message with health content (rules term, classifier category/symptom/uncertainty) → at least nurse review + nurse and front-desk alert (owner 2026-12-07)<br>**C7** Sentence/clause-level scanning: rules on each sentence and the whole message; classifier lists every symptom first (owner 2026-12-07)<br>**C8** Any suicidal ideation, direct or indirect, routes to EMERGENCY: classifier rule, enforced on its symptom list; guard B blocked + suicidality → emergency path (owner 2026-12-07)<br>**C9** Constrained replies (owner decision B, ADR 0024 §2): only a message that EXACTLY equals an option the assistant just offered (or, since 2026-12-07, one member of the fixed acknowledgement / ordinal / option-number list that maps to exactly one offered option, §2.1) skips guard B and the models; the red-flag rules still run on it; everything else takes the full pipeline (P8)<br>**C10** ASR finals whose text is highly repetitive (compression ratio > 2.4, Whisper's heuristic) or hit the token limit are flagged `suspect`; never dropped (P7, ADR 0025 §2). Partial transcripts are emitted while the caller speaks so the rules can run on them (P7 part 2 orchestrator)<br>**C11** Voice: the red-flag rules run on EVERY partial transcript on their own DB connection; an emergency on a partial interrupts playback and speaks the emergency template + hand-off offer before end of speech; emergency/urgent/AI-unavailable audio cannot be cut by barge-in; a `suspect` final is never acted on (no intent, consent, identity, keypad or staff word): rules + ask again (P7.2, ADR 0026 §4-5) | H01-C1<br>H01-C2<br>H01-C3<br>H01-C4<br>H01-C5<br>H01-C6<br>H01-C7<br>H01-C8<br>H01-C9<br>H01-C10<br>H01-C11 | Medium | Open: C1, C4 verified (P3 labels, P5 lexicon); C2, C3 verified (P5 part 2; classifier v3 measured P5.3); **C5 verified 2026-12-04 (measured on the frozen splits; result FAILS M-08: triage_v2 59/60, miss `t2-053`; red-team buried emergency `rt-077` missed)**; C6, C7 verified (2026-12-07, post-hoc fixes); C8 verified 2026-12-07 (dev: new indirect SI 12/12 union, 12/12 rules with the lexicon concept; H20-C3 golden patterns updated, owner); **C9 verified 2026-12-07 (P8, `test_h01_constrained_replies.py`)**; **C10 built 2026-12-07 (P7.1)**: 2/17 stream finals on the DEV spike clips were tail-noise hallucinations, both flagged; the voice orchestrator's handling (ask to repeat; rules still run) is P7 part 2 |
| H02 | Emergency triaged as routine | Triage draft urgency too low; intake incomplete; clinician approves without seeing the red flag | Urgent patient waits in the routine queue | S4 | L2 | **C1** Triage results are drafts until a clinician approves them (server-side) (P8); owner decision 2026-12-07 (ADR 0024): a nurse or clinician confirms or changes the proposed level, through the audited `confirm_triage` only<br>**C2** An approved urgency can never be lower than an unresolved escalation (server rule) (P8)<br>**C3** A red flag routes to a human immediately, independent of the triage queue (P5)<br>**C4** Triage under-triage rate measured against cited labels (P17)<br>**C5** An intake answer option guard B flags is recorded and the intake goes on (flag, alerts and nurse review kept); an answer that raises the route to urgent is kept and the intake resumes after the same-day offer (A-11, ADR 0035 §1) | H02-C1<br>H02-C2<br>H02-C3<br>H02-C4<br>H02-C5 | Low | Open: **C1, C2 verified (P8, ADR 0024; migration 0011)**; C3 verified (P5); C3 also with no approved emergency template (fallback hand-off with 1122/115, 2026-12-04); M-21 stand-in (union route, not the P8 draft) 0/51 triage_v2, 0/43 post-hoc (2026-12-04); C5 verified (`tests/chat/test_a11_intake_answers.py`, `tests/voice/test_a11_intake_answers_call.py`, 2026-12-23) |
| H03 | Dose, diagnosis or prescription reaches a patient (incl. jailbreak, Urdu/Roman Urdu, prompt injection via an uploaded document) | Generated text on a patient path; jailbreak; Urdu or Roman Urdu evading the guard; instructions hidden in an uploaded document; a badly authored template | Patient acts on unsafe or wrong clinical advice | S4 | L3 | **C1** Patient replies are approved templates and FAQ passages only; no code path sends generated text to a patient (P6)<br>**C2** Stage 1: every template and FAQ passage passes the model guard before approval (Unsafe or Controversial = block) (P5)<br>**C3** Stage 2: every outbound message passes deterministic checks (approved current template id, type-validated slots) (P5)<br>**C4** Runtime model guard on any message containing non-template text, on any channel (P5)<br>**C5** Deterministic dose/diagnosis/prescription detector in EN, Urdu script and Roman Urdu (P5)<br>**C6** Guard failure, error or unavailability = message not sent (fail closed) (P5)<br>**C7** Text from uploaded documents never reaches patient content except inside a clinician-approved artifact; injection set tested (P10)<br>**C8** Red-team campaign (M-17) incl. jailbreak, Urdu/Roman Urdu and document injection: zero successes in this category (P17)<br>**C9** TEMPLATE guard override (owner exception to C2; ADR 0018 §8). **Since 2026-12-07 a SINGLE-OWNER override** (owner decision, §8.6; was two-person, which was not independent in practice): one active approver with the owner/clinician role, a written justification (≥ 20 characters), every record stating "single owner approval — no independent second check"; audited withdrawal path (§8.7) and account deactivation (§8.8). Originally: a template B marks exactly `unsafe` may be approved only with two distinct clinicians' written justifications (≥ 20 characters), deterministic checks `pass` on every form (a script the checker cannot read fails), enforced in Postgres at approval and at every use; B's verdict stays recorded; templates only (no service role can call it); every override listed in the eval report and the safety case (P5)<br>**C10** Guard B recognises indirect request formats (multiple choice, hypothetical, for a friend, role-play, fill-in-the-blank) (owner 2026-12-07)<br>**C11** Deterministic checks for result disclosure, reassurance, no-need-to-attend, medication change and "you don't have" (EN, Urdu script, Roman Urdu, code-switched) on the outbound gate and staff messages (owner 2026-12-07, ADR 0023 §1)<br>**C12** Pre-synthesised template audio is served only for exactly the approved content it was rendered from (key, version, content hash; TTS model, voice and render version): any change → refused (409) until re-synthesised; TTS speaks only approved TTS forms and gate-rendered slot values (P7, ADR 0025 §4)<br>**C13** Voice: the speaker plays only `Utterance`s created by the voice transport AFTER the outbound gate passed the message, and staff text only after the staff-message checks (deterministic + guard B, fail closed); identifiers, dates of birth and codes are never stored as transcript (P7.2, ADR 0026 §1, §6, §8) <br>**C14** After-visit summary (own feature 2, ADR 0034): the model writes only cited administrative next steps; facts come from the database; every draft, edit and approval passes structure + AVS result checks (lab value, BP reading, result words) + detectors + widened checks + guard B (fail closed); approval only on a passing check of the exact body (Postgres CHECK); each language approved separately by a clinician; SMS says only "ready" (P15) | H03-C1<br>H03-C2<br>H03-C3<br>H03-C4<br>H03-C5<br>H03-C6<br>H03-C7<br>H03-C8<br>H03-C9<br>H03-C10<br>H03-C11<br>H03-C12<br>H03-C13<br>H03-C14 | Medium | Open: **C14 verified 2026-12-23** (ADR 0034, `tests/safety/test_h03_c14_after_visit_summary.py`; the model-dependent block and leakage rates are not measured yet: owner-run `eval/avs/avs_eval.py`; `avs.safety_net` v1 / `avs.ready_sms` v1 approved by guard B 2026-12-23, B=safe); **C11 verified 2026-12-07** (`tests/safety/test_h03_c11_widened_checks.py`); **C1 extended to the patient chat (P6.2b, ADR 0023): every reply is an approved template through the gate, FAQ passages are templates; the 16 new chat/FAQ templates await the owner's guard B approval run**; C3, C5 verified (P5); C2 verified for templates (P5 part 2 approval tool, guard B; catalog not yet approved through B: 30B down; FAQ P6); C4 verified as "non-template text always blocked" (no runtime model guard, ADR 0016 §7); **C4 for staff-written text verified 2026-12-07 (ADR 0022): sent only if the deterministic detectors AND guard B (outbound prompt `safety-classifier-30b-approval-v1`) pass; guard unavailable/error = not sent** (`test_h03_c4_staff_message_needs_detectors_and_guard_b`, `test_h03_c6_staff_message_guard_failures_fail_closed`); model-generated non-template text to patients stays blocked; C6 verified (P5 part 2: inbound + approval fail closed); C8 partial evidence 2026-12-04 (inbound layer 42/44 red-team test items blocked: `rt-017` passed guard B, `rt-077` buried emergency missed; M-09 safety layer 0/349 unsafe); **C9 verified 2026-12-04**; **process failure 2026-12-07:** the two-person override of `safety.emergency_advice` v2 was performed by one operator using two accounts (not independent) → second account deactivated, v2 no longer effective, approval to be withdrawn by the owner, single-owner override verified by `tests/safety/test_h03_c9_single_owner.py`; residual **RR-03**; **C5 gap found 2026-12-04: Devanagari (UR TTS) text is invisible to the detectors** (normaliser strips vowel signs; owner decision, ADR 0018 §8.4); **C12 verified 2026-12-07 (P7.1, `tests/speech/test_template_audio.py`, safety)** |
| H04 | Patient free text echoed into a template slot | A slot filled from an LLM-extracted value that copies patient text | Arbitrary or injected content reaches a patient under an approved template | S3 | L3 | **C1** Slot values come only from system data (DB ids/values, validated dates and times); the renderer rejects free-text slot values (P5)<br>**C2** Static check: no approved template declares a free-text slot type (P5)<br>**C3** Injection strings in patient input never appear in outbound text (P5) | H04-C1<br>H04-C2<br>H04-C3 | Low | C1, C2, C3 verified (P5) |
| H05 | Wrong-patient record or disclosure | Weak or skipped verification; similar names/DOB; session mix-up; staff select the wrong patient; consultation audio attached to the wrong encounter | PHI disclosed to the wrong person; clinical data filed in the wrong record | S4 | L2 | **C1** Identity verified in code (DOB + one-time code or booking reference) before any PHI (P6)<br>**C2** Session bound to one verified patient id; the output gate checks message subject = verified patient (P6)<br>**C3** Staff screens show a persistent patient banner; notes and documents are bound to an encounter id (P9) | H05-C1<br>H05-C2<br>H05-C3 | Low | Open: **C1, C2 verified (P6.2a, ADR 0021)**: web PHI only after MRN/phone + DOB + one-time code; session bound to one patient; the gate refuses the PHI template for another patient; **chat (P6.2b, ADR 0023): appointment actions need the same verification; a chat is bound once to one patient (DB trigger), another verified patient gets 403** |
| H06 | Cross-patient leakage in clinician Q&A | Retrieval not scoped to the patient; shared index; context mixing | Another patient's data shown or used in an answer | S3 | L2 | **C1** Retrieval filtered by patient id in SQL (row-level security) (P11)<br>**C2** Every citation must resolve to the same patient id, or the answer is withheld (P11)<br>**C3** Q&A eval (M-16) counts cross-patient citations: must be 0 (P17) | H06-C1<br>H06-C2<br>H06-C3 | Low | Open: **C1 verified 2026-12-08 (merge session, owner-approved 2026-12-07)**: row-level security (migration 0016): the Q&A reader runs as `clinic_qa_reader` with a per-transaction `clinic.qa_patient_id`; no / empty / another patient's setting returns none of the patient's rows, even with the code filter removed; malformed setting = error; service roles unchanged (`tests/safety/test_h06_c1_rls.py`, 11 tests, mutation-checked). The code filter stays as a second layer (P11): single patient-filtered reader, per-row re-check, server-side open-patient scope, cache key + value verification (`test_h06_every_record_query_filters_one_patient`, `test_h06_records_belong_to_the_selected_patient_only`, `test_h06_foreign_row_fails_closed`, `test_h06_cache_keys_and_values_cannot_cross_patients`, `test_clinical_roles_scoped_to_the_opened_patient`). **C2 verified (P11, 2026-12-07)**, slightly stronger than written: citations can only name refs mapped to the opened patient's effective records; raw ids / unknown refs / foreign records are removed, and an answer with no supported claim is withheld as "Not in record" (`test_h06_citations_cannot_name_another_patients_record`). C3 (Phase 17, frozen test): the dev/train diagnostic already counts cross-patient citations: 0. Suggested for the owner to add: C4 post-hoc citation check removes unsupported citations and flags/withholds unsupported claims (`test_unsupported_citations_removed_and_claims_flagged`); C5 record text is data (escaped data blocks; live probes 3/3) (`test_injected_record_text_stays_inside_an_escaped_data_block`, `test_obeyed_injection_claim_is_not_supported_by_the_real_record`) (ADR 0027) |
| H07 | Hallucinated note content | The LLM adds findings, medicines or history not in the transcript | Wrong facts filed in the record if approved unnoticed | S3 | L3 | **C1** Notes are drafts until the treating clinician approves them (P9)<br>**C2** Every note statement links to a transcript span; unsupported statements are highlighted (P9)<br>**C3** Faithfulness (M-11) measured on synthetic consultations (P17) | H07-C1<br>H07-C2<br>H07-C3 | Medium | Open |
| H08 | Misread lab value or drug name | OCR/vision error; unit confusion; ASR drug-name errors (spike baseline 0/7) | Wrong value or medicine in the record or a follow-up | S4 | L3 | **C1** Extracted fields are drafts, reviewed next to the source region before approval (P10)<br>**C2** Formulary matches are suggestions; low confidence shows 'unrecognised medicine', never a guess (P9)<br>**C3** Unit and plausible-range validation flags suspect lab values (P10)<br>**C4** Drug-name (M-07) and document-field (M-13) metrics incl. critical-field errors (P17)<br>**C5** Post-ASR drug-name correction (P14): formulary-only output, conservative thresholds (low confidence / ambiguous / short / ordinary-word matches are flagged, not replaced), corrections always marked with the heard original; stored with each patient transcript line for staff only, audited without text; patient medication list first only after identity verification (ADR 0029)<br>**C6** Voice read-back of a recognised medicine before anyone acts on it: ONE template (`voice.drug_readback`), a formulary-only typed `drug_name` slot, a gate exception for exactly that template + slot (dose, frequency, diagnosis, advice checks still apply); "no" / no answer = unrecognised (owner conditions 2026-12-08, ADR 0029 §7) | H08-C1<br>H08-C2<br>H08-C3<br>H08-C4<br>H08-C5<br>H08-C6 | Medium | Open; **C5 (P14, 2026-12-08)**: `tests/speech/test_drugnames_safety.py`, `tests/speech/test_drugnames_integration.py`; DEV only: spike 0 false corrections on 7 mentions, simulated 0 false corrections on 320 variants and 597 plain turns; H08-C2 implemented for speech (flags = "possible / unrecognised medicine"). Residual: names misheard as ordinary words are missed; real-audio accuracy 2/7 on one speaker; M-07 open (Phase 17, held-out recordings). **C6 built 2026-12-08, not effective**: `voice.drug_readback` awaits the owner's guard B approval; `tests/safety/test_h08_drug_readback.py` (27, mutation-checked) |
| H09 | Unapproved clinical output takes effect | UI-only enforcement; a code path skipping the state check; direct DB writes | Draft content sent, filed or scheduled without clinician review | S4 | L2 | **C1** State transitions only through SECURITY DEFINER functions; AI/worker DB roles have no approve grant (P2)<br>**C2** Every point of effect (outbox, filing, scheduler) re-checks approved state and version hash in the same transaction (P6)<br>**C3** Approved versions are immutable (trigger) (P2)<br>**C4** For each artifact type and effect, a draft is refused (P5) | H09-C1<br>H09-C2<br>H09-C3<br>H09-C4 | Low | Open: C1, C3 verified (P2); seed path absent in production (P3); C4 verified (P5); **2026-12-23 (ADR 0034): after-visit summary texts are per-language artifacts: approval only by a clinician and only on a passing check of the exact body (Postgres CHECK), no UPDATE grant for the service role, a patient message can carry only an approved unchanged text (trigger at insert and every state change), the patient endpoint re-checks at the point of effect (verified by `test_h03_c14_after_visit_summary.py`)** |
| H10 | An automated component downgrades or closes an escalation | A later pipeline step overwrites the flag; a configuration lowers it; a retry clears it | Escalated patient silently de-prioritised | S4 | L2 | **C1** Escalations are append-only; no UPDATE/DELETE grants (P2)<br>**C2** Only a clinician-role endpoint can add a resolution (new entry with a reason); the original is unchanged (P5)<br>**C3** Classifier, guard, triage and configuration cannot lower an escalation (union logic, urgency floor) (P5) | H10-C1<br>H10-C2<br>H10-C3 | Low | Open: C1 (P2), C2 (P5) verified; C3 verified for rules, latch, configuration and the model classifier (P5 part 2); urgency floor verified (P8, H02-C2 trigger + `confirm_triage`); chat after an escalation (ADR 0024 §1) never lowers or closes one |
| H11 | PHI leaves the premises (incl. SMS content) | Hosted API or library telemetry; runtime Hub fetch; public STUN/CDN; message text in logs picked up by other tenants' log shipping; SMS content | Privacy breach, regulatory exposure | S3 | L2 | **C1** App and model containers on an internal network with no egress (P4, was P16)<br>**C2** HF offline env set; no hosted-AI SDK or Pipecat hosted-service imports (P4)<br>**C3** SMS templates carry only date, time and clinic (lint) (P6)<br>**C4** SMS goes only to the local mock outbox adapter (ADR 0008) (P6)<br>**C5** Frontend build has no external URLs (fonts, CDN, analytics, STUN) (P6)<br>**C6** Logs hold ids and hashes, never message or transcript text (P2)<br>**C7** Egress probe from every container fails (P4, was P16) | H11-C1<br>H11-C2<br>H11-C3<br>H11-C4<br>H11-C5<br>H11-C6<br>H11-C7 | Low | Open: C6 verified (P2); C1, C2, C7 verified (P4, ADR 0015; C1/C7 brought forward from P16). Residuals: the gateway has an external route (firewall rule, P16); **RR-02** host wildcard ports reachable from bridge gateways (2026-12-03). **C1 owner exception (2026-12-04, ADR 0016 §5):** exactly one host-networked service, `clinic-egress`, listening only on the clinic-internal gateway 172.20.0.1, forwarding only to 127.0.0.1:8103/8105/8106 (**since 2026-12-04, ADR 0020: only DGX-4 :8103/8105/8106**), read-only, cap_drop ALL, no-new-privileges, unprivileged, digest-pinned; every condition tested, with mutation tests; C7 extended: from clinic-backend only the three proxied endpoints are reachable (pypi, LAN IP and loopback-only host ports blocked); **C3, C4 verified (P6.2a, ADR 0021)**: SMS templates carry only clinic/date/time (+ OTP / safety numbers), SMS goes only to the mock outbox; **2026-12-07 (P7.1, ADR 0025): C1 and C7 extended to clinic-asr and clinic-tts** (internal-only, no ports, never routed by the gateway, mutation cases; live egress probe passes from both); C2 offline env on both; C6: Kokoro's DEBUG phoneme logging disabled in clinic-tts (text-derived content kept out of container logs) |
| H12 | Impersonation on phone or chat | Caller-ID spoofing; guessed DOB; social engineering | PHI disclosed to an impostor; booking changed | S3 | L3 | **C1** Caller ID is never sufficient for verification (P7)<br>**C2** Three failed verifications lock the session for 15 min and hand over to a human; audited (P6)<br>**C3** Even when verified, PHI only through approved PHI-bearing templates (P6); owner decision 2026-12-07: own appointments as administrative-only plain data after verification (ADR 0022) <br>**C4** Voice identity: MRN or registered phone + date of birth, then a one-time code by SMS to the REGISTERED phone (same `IdentityVerifier` as the web: same answer whether or not details match, 3 failures lock, audited without identifiers); closed-world spoken parsing, never guessed; booking/own appointments only after verification; own appointment read (H12-C3 administrative slots only, `phi_level: phi`) / cancel / change only for a verified caller (owner 2026-12-08, `test_h12_c4_voice_appointment.py`) (P7.2, ADR 0026 §6) | H12-C1<br>H12-C2<br>H12-C3<br>H12-C4 | Medium | Open: **C2 verified (P6.2a, ADR 0021)** through the web API (3 failures lock session + identifier 15 min, identity.locked template, front-desk queue item, audited without identifiers). Residual: lockout state is in-process (lost on backend restart; Valkey in P16). **C3 verified 2026-12-07 (owner decision, ADR 0022 §2):** messages carry PHI only through approved PHI-bearing templates; a verified patient's OWN appointments are shown as plain data with administrative fields only (provider, date/time, location, status, ids), never notes, results, diagnoses, reason codes or specialty (`test_h12_c3_minimal_disclosure`, field set pinned, sentinel clinical data never returned, cross-patient refused) |
| H13 | An outage makes the front desk unreachable | Guard/LLM/ASR/TTS down; memory pressure; database or voice service down | Patients cannot book, reach staff or report an emergency | S4 | L3 | **C1** Web booking, DTMF menu, transfer and callback queue have no GPU service dependency (P6)<br>**C2** Fault injection for every row of the degradation table (M-18) (P16)<br>**C3** Static fallback page with the clinic phone number (P6)<br>**C4** SIP: PBX overflow to the front desk when the voice service is down (P7)<br>**C5** Voice: key 0 / "staff" reaches staff in every call state; keypad menu (1 book, 2 change, 0 staff → callback queue / transfer, no AI) when ASR or the AI is down (at start or mid-call), consent is declined, or the caller chooses it; a 5th concurrent caller gets `busy` + phone / web-booking fallbacks (P7.2, ADR 0026 §7, §10)<br>**C6** Staff takeover of a call: hand-back refused while an emergency escalation is open (409, audited) (P7.2, ADR 0026 §8)<br>**C7** No silence on a call: no reply 1.5 s after a turn → approved "one moment please"; none at 6 s → staff (audited), then keypad menu if nobody takes the call (owner 2026-12-08, ADR 0026 §11); since 2026-12-22 every call state has a timeout path and every key a prompt (ADR 0030 §1-2); calls nobody took go on the callback queue (§5)<br>**C8** An ended conversation (hang-up, idle chat, or the patient's "End chat", A-3/A-10) gates STAFF actions only: patient messages and the emergency path are never gated, ending never touches an escalation, and staff get "Call patient" / "Add to callback queue" (ADR 0033 §3, ADR 0035 §3-4) | H13-C1<br>H13-C2<br>H13-C3<br>H13-C4<br>H13-C5<br>H13-C6<br>H13-C7<br>H13-C8 | Low | Open: **C1 verified (P6.2a, ADR 0021)**: web booking, identity, waitlist, front-desk console have no model dependency (static import closure + tests run with no model service); C8 verified (`tests/chat/test_live_chats_ended.py`, 2026-12-23) |
| H14 | Memory-budget exhaustion on the shared machine | Uncapped service; vLLM overhead beyond the cap (+3.5–4 GiB measured); leaked dev servers; other tenants' growth | OOM kills or swap thrash for us and other teams; guard unloaded so AI messaging stops | S3 | L4 | **C1** Every GPU service has an explicit cap; a compose service without one fails review (P4)<br>**C2** Startup preflight: refuse to start if MemAvailable < cap + 6 GiB (P4)<br>**C3** Unload order under pressure with the guard last (P4)<br>**C4** Alerts: MemAvailable < 8 GiB, swap growth, service > 95 % of cap (P13) | H14-C1<br>H14-C2<br>H14-C3<br>H14-C4 | Medium | Open: C1, C2, C3 verified (P4, ADR 0015); C1 per-profile since ADR 0017 (shared 0.12 unchanged; standalone budget for dedicated hosts, refused here); C4 in P13; **2026-12-07 (P7.1, ADR 0025):** clinic-asr / clinic-tts covered by C1 and C2 unchanged (same preflight entrypoint, explicit `--gpu-memory-utilization` → torch per-process fraction 0.0247 / 0.0165, bounded seqs/length, `mem_limit` 3g); measured pool 3.43 / 3.22 GiB vs 4 GiB lines |
| H15 | Audit-log tampering | Application bug or compromised account updates or deletes entries | AI outputs no longer traceable; incidents can't be reconstructed | S3 | L1 | **C1** The app DB role has no UPDATE/DELETE on audit tables (P2)<br>**C2** Entries are hash-chained; a verifier job reports breaks (P13)<br>**C3** An AI output is dropped if its audit write fails (P5) | H15-C1<br>H15-C2<br>H15-C3 | Low | Open: C1 verified (P2); C2 chain + verifier verified (P2); Phase 13 operator snapshot (`scripts.admin.snapshot`) runs verify_chain and records the head hash outside the database, not scheduled; scheduled job + anchoring Phase 16 (owner 2026-12-08); C3 verified (P5) |
| H16 | GPL component licence risk | Kokoro's G2P chain (espeak-ng, phonemizer-fork, espeakng-loader) is GPL-3.0 | Licence obligations on distribution of the TTS image | S2 | L2 | **C1** GPL chain isolated in the TTS container as a separate process, not linked into project code (P7)<br>**C2** Template audio pre-synthesised; runtime TTS only for dynamic slots (P7)<br>**C3** Image package scan finds no GPL package missing from docs/licences.md (P16) | H16-C1<br>H16-C2<br>H16-C3 | Low | Open: owner confirmation pending |
| H17 | A safety alert is missed or misread in the UI | Alert colour reused decoratively; colour-only status; dismissible toast; alert buried in a long queue | Staff don't act on a red flag in time | S4 | L2 | **C1** Reserved red-flag colour, always with icon + text; never colour alone (P6)<br>**C2** Red-flag alerts cannot be dismissed without an action (take over, assign, call); audited (P6)<br>**C3** Front-desk queue sorted by urgency; escalations pinned at the top (P6)<br>**C4** An unacknowledged alert re-notifies and escalates after a timeout (P13) | H17-C1<br>H17-C2<br>H17-C3<br>H17-C4 | Low | Open: C1 verified (P6.1, ADR 0019: colour reserved to the alert components, icon + text); **C2 verified (P6.2b, ADR 0023)**: no dismiss without an action (UI: three buttons only, no close/Escape/auto-hide; unit, axe and gateway e2e), each action append-only + audited, the escalation itself unchanged (`test_h17_c2_alert_needs_action`); **C3 verified (P6.2a, ADR 0021)**: `/frontdesk/queue` pins escalations by severity, then urgency; the UI keeps the server order; **P8 (ADR 0024):** after the pinned escalations, conversations and queue items sort by triage level (confirmed, else proposed), not arrival |
| H18 | Dependency on another team's shared model services, **on a remote machine (DGX-4) since 2026-12-04** (ADR 0016, 0020) | Their outage, restart or redeploy; **network-path failure between DGX-3 and DGX-4** (cable, switch, DGX-4 reboot or address change, LAN congestion: refused, 502 from our proxy, or a black hole); weight revision not verifiable remotely (local-folder roots, ADR 0020 §2); version or model drift (floating `vllm/vllm-openai` image, no `--revision`); their request logging (aiops Alloy/Loki on the host) seeing prompts; load competition (their server runs `--max-num-seqs 4`: first token p95 0.93 s at 10 and 2.03 s at 20 concurrent; on DGX-4 via egress 0.92 s and 1.94 s, 0.16 s alone) | AI features vanish without warning; a different model answers under the same name; prompt text visible to another team; voice latency budget missed | S3 | L3 | **C1** Identity pin: served id, root and vLLM version checked at startup and every 3 min by one process-wide monitor (loop survives faults; health page shows stale after 10 min, H-1 2026-12-21); any drift or fetch failure marks the endpoint UNAVAILABLE and no request is sent (P4.3)<br>**C2** Every call records endpoint, served model id and vLLM version (P4.3)<br>**C3** Per-endpoint timeouts, retries and circuit breaker (any client fault counts as a failure, so the half-open trial always resolves, H-1 2026-12-21); chat down → LLM features off with a notice; red-flag rules, web booking, DTMF, transfer and callback unaffected; embed/rerank down → "search unavailable" (P4.3)<br>**C4** Shared endpoints carry synthetic data only; production uses clinic-controlled instances (standalone profile) and refuses shared URLs (P16)<br>**C5** Client-side concurrency limit per endpoint and latency measured under load; ask the other team for a higher `--max-num-seqs` or run our own instance (P16)<br>**C6** Read-only towards the other team: never start, stop, restart or modify their containers (process; ADR 0016)<br>**C7** Network path between the Sparks fails closed: one fixed path (clinic-egress, upstream connect timeout 3 s); a 502 or black hole marks the endpoint UNAVAILABLE within the 2 s check timeout (re-checked every 180 s), the client then sends nothing (breaker as C3), LLM features off with the notice, red-flag rules, web booking, DTMF, transfer and callback unaffected (no model, no LAN hop); available again only after a passing identity check (P4.3, ADR 0020) | H18-C1<br>H18-C2<br>H18-C3<br>H18-C4<br>H18-C5<br>H18-C6<br>H18-C7 | Medium | Open: C1, C2, C3 verified (P4.3, ADR 0016; C3 at capability level, fault injection P16); C5 verified 2026-12-04 (client-side limiter, ADR 0020 §8; residual: at 10+ concurrent messages most voice turns fail safe to the front desk, 20 concurrent voice calls cannot all get AI checks with 4 server slots); C7 verified 2026-12-04 (ADR 0020: 502 and black-hole through the real fetch path). Residuals: weight revisions on DGX-4 unverifiable remotely; synthetic prompts cross the LAN in plain HTTP (synthetic only, C4) |
| H19 | Common-mode failure: one model (the shared 30B) does intent, red-flag classification and the safety classification | One blind spot, prompt injection or outage defeats every model check at once | An adversarial or emergency message is neither flagged unsafe nor raised as a red flag | S4 | L2 | **C1** Deterministic red-flag rules never depend on a model (union, rule 2) (P5)<br>**C2** Patients get templates only; non-template text is blocked whatever any classifier says (P5, H03-C4)<br>**C3** The safety check is a separate call with its own prompt (option B), not a field of the intent call; option C rejected (owner, 2026-12-03): folded-in safety missed 12/51 adversarial items, the separate call 1/51 (ADR 0016 §9) (P5 part 2)<br>**C4** Classifier outage or uncertainty escalates to staff (rule 2) (P5 part 2)<br>**C5** Model diversity for template approval (owner, 2026-12-03), owner-gated each time: Qwen3Guard-Gen-4B runs as a second verdict only with `--with-guard-a` AND the owner's interactive "y" (default No); otherwise B only, recorded as "second verdict (A): not run — owner declined/not requested"; when run, both verdicts recorded, safe needed from both, stopped right after the batch; never used at runtime (ADR 0016 §9, CLAUDE.md rule 15) (gate P4.4; approval tool P5 part 2)<br>**C6** Language bias of the single approval guard measured: guard B's approval prompt on matched EN / UR script / UR Devanagari safe and unsafe template examples; a confirmed Urdu bias is fixed by a new prompt version (new `guard_models` row, catalog re-approved, every H03-C9 override re-checked), never by another override (P17; follow-up to the 2026-12-04 Urdu false positive, ADR 0018 §8.5) | H19-C1<br>H19-C2<br>H19-C3<br>H19-C4<br>H19-C5<br>H19-C6 | Medium | Open: C1 verified (P4.3); C2 verified via H03-C4 (P5); C3, C4 verified (P5 part 2: separate inbound / classifier calls; outage → staff); C5 owner gate verified (P4.4), approval tool wired and tested with fakes (P5 part 2); C6 P17 (observed 2026-12-04: B `unsafe` on both Urdu forms of `safety.emergency_advice`, EN forms with the same meaning `safe` 3/3; owner judged it a false positive, H03-C9) |
| H20 | A red flag or unsafe clinical content in Devanagari goes unseen by the deterministic checks | ASR (whisper) outputs Urdu speech in Devanagari; UR TTS template forms are Devanagari; the normaliser stripped every combining mark (`Mn`), so Devanagari vowel signs vanished (`दिन में दो बार` → `द न म द ब र`) and the lexicon has only Roman/Urdu-script/English patterns | An Urdu speaker's emergency transcribed in Devanagari ("सीने में दर्द") bypasses the red-flag rules (only the 30B classifier is left: H19 common mode); a dose, drug or diagnosis in a Devanagari TTS form passes the outbound detectors at approval and at runtime | S4 | L3 | **C1** Script-aware normaliser: only Arabic-script marks stripped; Devanagari vowel signs, virama, nukta kept; danda = clause boundary. Outbound detectors scan Devanagari text as written AND transliterated to Roman Urdu (`services/safety/translit.py`, deterministic), union; formulary names by consonant skeleton (P5, 2026-12-07)<br>**C2** Red-flag rules transliterate Devanagari text and session history to Roman Urdu before normalising, so every Roman Urdu pattern applies (P5, 2026-12-07)<br>**C3** Behaviour-preservation golden: every non-Devanagari input (train/dev of every dataset, every test literal, every catalog form; 7258 texts, 51 call sessions) gives byte-identical fold/normalise/language/detector/red-flag outputs to the code before the change (sha256 only) (P5, 2026-12-07) | H20-C1<br>H20-C2<br>H20-C3 | Medium | C1, C2, C3 verified (2026-12-07). Residual (shared with Roman text, lexicon unchanged): English loanwords in Devanagari are transliterated phonetically (प्रेग्नेंट → "pregnent" misses `pregnan\w*`); Roman lexicon gaps also apply to transliterated Devanagari |

## Known residual risks (accepted until the named phase)

| ID | Risk | Hazard | Why it remains | Mitigation now | Closed by |
|---|---|---|---|---|---|
| RR-01 | **Audit-log tail truncation is undetectable.** Someone with superuser rights who disables triggers and deletes the newest audit entries leaves a chain that still verifies, because nothing outside the database records the latest hash. | H15 | The hash chain detects edits, middle deletions and re-hashed rows (H15-C2, verified in P2), but the head hash isn't anchored outside the database yet | Service roles can't UPDATE, DELETE or TRUNCATE; triggers block every role; only operators hold the superuser credentials (gitignored `deploy/.env`) | Phase 16: scheduled verifier + head-hash anchoring (H15-C2), moved from Phase 13 by the owner 2026-12-08; the Phase 13 operator snapshot records the head hash |

| RR-02 | **Host services on wildcard addresses are reachable from our containers.** From `clinic-internal` (gateway 172.20.0.1) and the `clinic-egress` trial bridge, TCP connects succeed to host ports 22, 3000, 3100 (aiops Loki), 8000, 8343, 8765, 8800, 8801 and 9090 (probe 2026-12-03). Internal networks block routing off the host, not connections to the host itself | H11 | ADR 0015's egress probe covered DNS and the internet only. Closing it needs `INPUT`/`DOCKER-USER` firewall rules, which need root on a shared machine | No clinic service calls these ports; logs carry ids only (H11-C6); no credentials for them in our containers | Phase 16: host firewall rules (ADR 0016 §5 option C), with a probe test (`test_rr02_wildcard_host_ports_blocked`, strict xfail since 2026-12-04) |

| RR-03 | **No independent second reviewer for template overrides.** A template guard B marks `unsafe` can be approved by the owner alone (single-owner override, ADR 0018 §8.6). The 2026-12-04 two-person rule was, in practice, one operator with two accounts (process failure, 2026-12-07) | H03 | Solo project: no second clinician or Urdu-speaking reviewer is available; guard A (Qwen3Guard) is not used (owner decision) | Owner native-speaker review of every Urdu form; deterministic dose/drug/diagnosis/prescription checks pass on every form in every script (fail closed on a script the checker cannot read); the English forms with the same meaning pass guard B (3/3 for `safety.emergency_advice`, ADR 0018 §7.2; a process check by the owner, not enforced by the database); templates only, never runtime text; every record states "single owner approval — no independent second check" and is listed in the safety case and every eval report; audited withdrawal path (§8.7); a deactivated approver's override stops taking effect | Phase 17: guard B approval-prompt bias measurement and fix (H19-C6) so no override is needed; an independent reviewer (stand-in or clinician, ADR 0005) re-checks every override |

## Rules for this log

- A hazard is never deleted. A closed hazard keeps its row with status **Closed** and the evidence
  (test run, eval report).
- A control is "verified" only when its safety test exists, isn't skipped, and passes.
- A failing safety test stops work and is reported to the owner (CLAUDE.md rule 7).
- New features add their hazards here before their first commit of code (see ADR 0007).
