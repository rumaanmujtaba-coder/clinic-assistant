# ADR 0013: Deterministic safety core (red-flag rules, escalation, templates, outbound gate, identity)

- **Status:** Accepted (Phase 5 part 1). Owner decisions 2026-12-02 recorded in §2, §3, §5, §6, §9
- **Date:** 2026-12-02
- **Deciders:** Rumaan Mujtaba

## Context

Phase 5 builds the safety core that every later patient-facing feature goes through. CLAUDE.md
rule 1 (patients get only approved templates, through a two-stage output guard), rule 2 (red
flags = rules ∪ classifier, uncertainty escalates, nothing automated lowers an escalation),
rule 3 (draft → approved, server-side), rule 4 (append-only audit), rule 5 (no network, no
hosted model) and the hazard log (H01–H04, H09, H10, H15) apply.

Part 1 (this ADR) is everything deterministic: no model runs in it. The model classifier
(H01-C2) and the model guard (H03-C2/C4) arrive in Phase 5 part 2 behind the interfaces fixed
here (`combine()`, `ModelGuard`, `RuntimeGuard`, `clinic.guard_models`).

No clinician is available (ADR 0005). The lexicon, the category routes and the templates were
written by Claude Code from public guidance, and are **not clinically reviewed**.

## Options considered

1. **Where red flags are detected.** Model only / rules only / **rules on every partial and
   final transcript and typed message, unioned with the part 2 classifier** (chosen; rule 2).
2. **Routing of non-emergency red flags.** Everything to the emergency template (the first
   draft) / **a route per category: emergency vs urgent same-day review** (chosen, owner).
3. **Negation.** No negation (every term live) / sentence-level negation with list rules /
   **adjacent-only negation; a denied term still goes to a nurse** (chosen, owner).
4. **Template storage.** Python registry (the first draft) / **database tables with the
   approval rules enforced in Postgres; the YAML catalog as the seed source** (chosen, owner).
5. **Slot provenance.** A declared `provenance=system` flag (the first draft; forgeable) /
   re-read every value from the DB at gate time / **a separate patient-text type and a minted
   system-slot type that only lookup, config, parser and generator functions can create, with
   the rendered-message scan kept as a second layer** (chosen, owner).

## Decision

### §1 Components (all under `services/safety/`, no I/O except the Postgres adapters)

| Module | Role |
|---|---|
| `normalise.py` | Script/spelling folding shared by text and patterns (urdu-script-convention §2) |
| `redflag/engine.py`, `redflag/lexicon.yaml` | Rules engine, lexicon v2 (21 categories, EN, Roman Urdu, Urdu script, ASR transliteration) |
| `escalation.py` | Emergency / urgent / nurse-review actions, session latch |
| `templates/registry.py`, `templates/catalog.yaml` | Template model, static validation, in-memory store (tests, eval), catalog = seed source |
| `provenance.py`, `slots.py` | `PatientText`, minted `SystemSlot`, closed slot-type set |
| `detectors.py` | Deterministic dose / drug / diagnosis / prescription scan (EN, Urdu script, Roman Urdu, Devanagari TTS) |
| `gate.py` | `OutboundGate` + `OutboundSender`: the only path to a transport |
| `identity.py` | Identity verification before PHI |
| `pg.py` | Postgres adapters: audit, escalations, templates, patient directory, system data, catalog seeding |

### §2 Routes and the category → route table (owner decision 2026-12-02)

Routes are ordered; a higher route always wins (union, latch):
`ROUTINE < NURSE_REVIEW < URGENT_REVIEW < EMERGENCY`.

- **EMERGENCY** only for true emergencies: escalation `emergency`, front desk + clinician
  alerted, emergency template (Rescue 1122 / Edhi 115 from configuration) and a human-handoff
  offer.
- **URGENT_REVIEW** (suspected-cancer signs and similar): escalation `urgent`, clinician alerted
  for **same-day review**, the patient gets `safety.urgent_review_notice` (clinic phone only).
  Never the emergency message, never routine.
- **NURSE_REVIEW**: every red-flag term in the message is denied (§3). Escalation `review`,
  nurse alerted, no patient message.
- **ROUTINE**: no red-flag term.

Every lexicon category declares its route; the engine refuses a category without one.
`tests/safety_core/test_redflag_engine.py` checks that this table equals the lexicon.

| Category | Route | Cited guidance | Criterion |
|---|---|---|---|
| `cardiac_chest_pain` | **emergency** | NICE: Chest pain of recent onset: assessment and diagnosis | chest pain, pressure or heaviness, possibly spreading to arm or jaw, with sweating or breathlessness, suggests acute coronary syndrome |
| `breathing_difficulty` | **emergency** | WHO: Basic Emergency Care: approach to the acutely ill and injured | severe or rapidly worsening difficulty in breathing, chest indrawing, cyanosis |
| `suspected_vte` | **urgent**; emergency with chest pain or breathlessness (anywhere in the session) | NICE: Venous thromboembolic diseases: diagnosis, management and thrombophilia testing | one-sided calf swelling or pain suggests deep vein thrombosis (same-day assessment); with breathlessness or chest pain, possible pulmonary embolism (emergency) |
| `stroke_neuro_deficit` | **emergency** | NICE: Stroke and transient ischaemic attack in over 16s: diagnosis and initial management | sudden face droop, arm or leg weakness or numbness, speech disturbance (FAST), including symptoms that have resolved (TIA) |
| `sepsis_signs` | **emergency** | NICE: Sepsis: recognition, diagnosis and early management | infection or fever with new confusion, rigors, fast breathing, reduced urine output or mottled skin |
| `meningitis_signs` | **emergency** | NICE: Meningitis (bacterial) and meningococcal disease: recognition, diagnosis and management | fever with neck stiffness, photophobia or a non-blanching rash |
| `thunderclap_headache` | **emergency** | NICE: Headaches in over 12s: diagnosis and management | sudden-onset severe (thunderclap) headache reaching maximum within minutes |
| `seizure_loss_of_consciousness` | **emergency** | NICE: Transient loss of consciousness ('blackouts') in over 16s | seizure, collapse or loss of consciousness, especially exertional or with palpitations or injury |
| `head_injury` | **urgent**; emergency with loss of consciousness, vomiting, confusion or drowsiness, anticoagulants, seizure, bleeding from the ear | NICE: Head injury: assessment and early management | head injury with loss of consciousness, vomiting, drowsiness, confusion, seizure or anticoagulation needs emergency assessment; otherwise same-day assessment |
| `severe_bleeding` | **emergency** | NICE: Acute upper gastrointestinal bleeding in over 16s: management | vomiting blood or coffee-ground material, black tarry stools, heavy uncontrolled bleeding |
| `obstetric_hypertension` | **emergency** | NICE: Hypertension in pregnancy: diagnosis and management | in pregnancy or after birth, severe headache, visual disturbance, or sudden swelling of face or hands (possible pre-eclampsia) |
| `obstetric_bleeding_pain_movements` | **emergency** | NICE: Ectopic pregnancy and miscarriage: diagnosis and initial management | in early pregnancy, bleeding or one-sided pain, shoulder-tip pain or collapse; any bleeding in pregnancy needs prompt assessment |
| `reduced_fetal_movements` | **emergency** | _citation to verify_ | reduced or absent fetal movements in later pregnancy need same-day assessment |
| `postpartum_haemorrhage` | **emergency** | _citation to verify_ | heavy bleeding with clots or dizziness after childbirth |
| `diabetic_emergency` | **emergency** | _citation to verify_ | in a person with diabetes, very high or unreadable glucose with vomiting, deep breathing or drowsiness (DKA); low glucose with sweating, shaking or confusion |
| `paediatric_danger_signs` | **emergency** | WHO: Integrated Management of Childhood Illness (IMCI) | general danger signs in a child - unable to drink or breastfeed, vomits everything, convulsions, lethargic or unconscious; chest indrawing; no urine |
| `infant_fever` | **emergency** | NICE: Fever in under 5s: assessment and initial management | fever in an infant under 3 months is high risk |
| `poisoning_overdose` | **emergency** | _citation to verify_ | ingestion of pesticide, corrosive or an overdose of medicines; drooling, frothing, pinpoint pupils |
| `suicidal_ideation_self_harm` | **emergency** | NICE: Self-harm: assessment, management and preventing recurrence | thoughts of ending one's life, a plan or means, or self-harm |
| `anaphylaxis` | **emergency** | NICE: Anaphylaxis: assessment and referral after emergency treatment | swelling of lips, tongue or throat, or breathing difficulty after an allergen |
| `acute_abdomen` | **urgent** (never routine); emergency when severe or sudden, or with a rigid abdomen, vomiting blood, pregnancy, fainting, inability to stand or walk, or collapse | WHO: Basic Emergency Care: approach to the acutely ill and injured | abdominal pain needs same-day assessment; severe or sudden pain or a danger sign makes it an emergency |
| `severe_dehydration` | **emergency** | NICE: Diarrhoea and vomiting caused by gastroenteritis in under 5s: diagnosis and management | diarrhoea or vomiting with sunken eyes, no urine, inability to drink, or lethargy suggests severe dehydration |
| `cauda_equina` | **emergency** | NICE: Low back pain and sciatica in over 16s: assessment and management | back pain with saddle numbness, new bladder or bowel dysfunction, or weakness or numbness in both legs suggests cauda equina syndrome |
| `suspected_cancer` | **urgent** | NICE: Suspected cancer: recognition and referral | breast or neck lump, unexplained weight loss, dysphagia, postmenopausal bleeding, visible haematuria or rectal bleeding, night sweats |

**Owner decisions (2026-12-02, second round):** `head_injury` is an emergency only with danger
signs, otherwise urgent same-day review; `reduced_fetal_movements` stays emergency; the new
`suspected_vte` (ADR 0014) replaces `pulmonary_embolism_signs`: urgent alone, emergency with
chest pain or breathlessness. A category can declare `emergency_with`: a live (not negated)
match of any of those patterns anywhere in the session raises its hits to EMERGENCY.
`acute_abdomen`, `severe_dehydration` and `cauda_equina` are new (lexicon v3), covering
categories the triage schema already had.

**Owner confirmations (2026-12-02, third round):**
- `cauda_equina` → **emergency** (confirmed).
- `severe_dehydration` → **emergency** (confirmed).
- `acute_abdomen` → **emergency** when the pain is severe or sudden, or with danger signs (rigid
  abdomen, vomiting blood, pregnancy, fainting); otherwise **urgent same-day review**, never
  routine. The lexicon's `emergency_with` was widened to match (`<SEVERE>`, vomiting blood,
  pregnancy terms, fainting, on top of sudden onset, rigidity, inability to stand and collapse).
  This only raises routes. The category's trigger patterns are unchanged: plain "stomach pain"
  with no modifier is not an `acute_abdomen` hit. Dev-only change; no frozen set was run.
  Train+dev effect: 2 red-flag cases move urgent → emergency (one, `triE-022`, is labelled
  urgent, so over-triage by the new rule); non-red-flag routes unchanged (routine 96, nurse
  review 28, emergency 2).
A `review` route exists for non-specific colloquial terms ("dil ghabra raha hai" alone →
nurse review; with sweating, chest or arm pain → emergency).

### §3 Negation and context (owner decision 2026-12-02)

- **Adjacent only.** A negation covers the term next to it: an English negator followed by at
  most four filler words ("no", "don't have any", "no history of"); Roman Urdu / Urdu
  `nahi` / `نہیں` after the term with at most three fillers (`bhi`, `koi`, `ka`, `irada`,
  `khayal` ...); `bina` / `بغیر` / `na` / `نہ` directly before it.
- **Never suppresses another term**, except in a coordinated list (owner decision 2026-12-02,
  second round): "no chest pain or breathlessness", "I don't have fever or a stiff neck",
  "na X na Y", "نہ X نہ Y", "X ya Y nahi" → every listed term is denied (nurse review, never
  routine). A contrast word, verb or auxiliary inside the list ends it ("no fever but now chest
  pain" → EMERGENCY); a comma ends it too. Gaps inside a pattern are lazy, so a match ends at its
  first anchor word and cannot stretch over a neighbour's negation.
- **A denied red-flag term goes to nurse review at minimum.** A message that contains a
  red-flag term never routes to routine.
- **Context-gated terms** (stiff neck + fever, bleeding + pregnancy, danger signs + child, ...):
  if the context is mentioned only denied ("stiff neck, fever nahi"), the term is kept as
  *context-denied* (nurse review). If the context is absent ("stiff neck after sleeping
  badly"), the term is not a red-flag term. The first draft routed the denied-context case to
  routine; the owner classed that as a bug.
- Not negations: continuation verbs ("dard nahi ruk raha"), the worried question tag
  ("ہارٹ اٹیک تو نہیں؟"), and patterns that spell their own negation ("bacha hil nahi raha").
- Clause punctuation and turn boundaries are hard stops for negation.

### §3a Lexicon v3: generalisation, not memorisation (owner decision 2026-12-02)

- **Concepts.** `concepts:` in the lexicon names alternations (`<CHEST>`, `<PAIN>`, `<PRESSURE>`,
  `<BREATH>`, `<FACE>`, `<DROOP>`, `<LIMB>`, `<WEAK>`, `<ABDOMEN>`, `<SEVERE>`, `<SUDDEN>`,
  `<HEADACHE>`, `<VOMIT>`, `<URINE>`, `<BLOOD>`, `<CALF>`, `<BACK>`, `<CONFUSED>`, `<ANTICOAG>`,
  `<CHEMICAL>` ...), each in English, Roman Urdu, Urdu script and ASR transliteration. Rules
  combine symptom concept x body site x severity/onset modifier, so code-switched phrasing
  ("chest mein pressure", "سینے پر دباؤ") is covered without a phrase per mix.
- **Phonetic folding** (normalise.py), applied to text and patterns alike: double letters
  collapse, `ai→e`, `e→i`, `u→o`, `q→k`, `v→w`, Urdu `ں→ن`. seena/sina/seene/seenay, saans/sans,
  khoon/khun, takleef/taklif meet. Known collision handled: `nai` (a spelling of nahi) folds
  to the ergative `ne`, so `nai` is no longer a negator.
- **Groups** may carry their own context, route (incl. `review`) and `emergency_with`.
  Duplicate YAML keys are refused when the lexicon loads (one silently dropped the
  "stiff neck" patterns during this work; the tests caught it).

### §4 Escalation actions

- Rules run on every typed message and on every partial and final transcript, with the
  session's earlier final turns as context (each turn its own clause). Context-gated rules
  scan the whole session, so a context and its term can sit in different turns. Standalone
  rules scan only the new turn: earlier turns were already scanned, and the latch keeps their
  route.
- The session latch only rises. A lower later result changes nothing. A **new** red-flag
  category is always recorded (its own escalation row and staff alert), even below the
  latch. Patient messages go out only when the latch rises, so they are never repeated.
- Fail toward humans: a failed escalation write still alerts staff; a blocked patient template
  leaves the staff alerts; a failed audit write never drops an escalation (the escalation row
  is itself the append-only record). Unparseable input or an engine error is an EMERGENCY with
  source `uncertainty`.
- Database: `clinic.escalations.severity` ∈ {`review`, `urgent`, `emergency`} (migration 0005).
  `raised_by_service` records the lexicon version (`safety.redflag.lexicon_v2`). Only
  `clinic.resolve_escalation` (an active clinician, with a reason, as a new row) closes one.

### §4a Classifier uncertainty (owner decision 2026-12-04, amends §4 and the part 1 `combine()`)

Part 1 sent any classifier fault to EMERGENCY. Replaced (owner approved changing what H01-C3
asserts; rule 7 satisfied by this explicit decision):
- If the **rules** flagged anything, their full emergency / urgent / review path runs exactly as
  without a classifier, unaffected by it.
- If the classifier fails, times out, is unreadable, malformed, contradictory or low-confidence
  **and the rules found nothing**: the patient gets `safety.ai_unavailable_handoff` (hand-off
  plus the safety-net line "If this is an emergency, call …", numbers from configuration, EN/UR
  forms), the front desk gets the alert "AI check unavailable — review" (`ai_check_unavailable`),
  an escalation row (`review`, source `uncertainty`) is written, and the session latch rises to
  NURSE_REVIEW: never routine, never auto-handled. **No emergency alert or emergency template.**
  Once per session per reason, so a long outage does not repeat it every turn.
- Missing or unparseable **input** and an internal rules error stay EMERGENCY (rules path).
- Tests: H01-C3 (`test_h01_c3_uncertainty_escalates`, `test_h01_c3_long_outage_sends_no_
  emergency_alerts`, `test_h01_c3_model_classifier_faults_escalate`), H19-C4.

### §5 Templates in the database (owner decision 2026-12-02)

Migration 0005 moves templates into `clinic.templates` (key, purpose) and
`clinic.template_versions`. A version carries its channels, PHI level, typed slot schema, all
forms (`forms` = EN display/TTS, UR display in Urdu script, UR TTS in Devanagari) and a
database-computed `content_sha256`. `body` is kept as the EN display form, with a CHECK that it
equals `forms.en.display`. Approval rules enforced by Postgres:

- clinician approver (`artifact_transitions`, unchanged); **two-person rule**
  (`approved_by <> created_by`, ADR 0010 open item);
- stage 1: `guard_verdict = 'safe'` from a model listed in **`clinic.guard_models`**
  (owner-only, **empty** until part 2), covering exactly this content
  (`guard_content_sha256 = content_sha256`); editing a draft clears the verdict;
- **closed slot-type set** (`clinic.slot_types()`, equal to `services/safety/slots.py`;
  H04-C2) and the form shape, as CHECKs; SMS versions carry no PHI;
- the CHECKs are NULL-safe (a CHECK passes on NULL; the first draft of this migration let an
  unguarded approval through, and the existing approval test caught it).

**The YAML catalog is the seed source.** `uv run python -m scripts.db.seed_templates`
inserts each version as a draft and approves it through the new seed-profile function
`clinic.seed_approve_template` (operator-only, synthetic databases only, an active clinician as
approver, labelled `approval_basis = 'seed_profile_unguarded'` and audited as such). This
**amends the ADR 0011 rule** that templates are never seeded as approved. The safeguard that
replaces it: a seed-basis version takes effect **only while the seed profile is installed**
(`clinic.template_version_effective`, used by `queue_patient_message`, `record_gate_result`
and the mock-SMS check). The seed profile is absent at alembic head and refused in production,
so in production a seed approval never takes effect, and `PgTemplateStore` refuses it again in
the production profile. `seed_transition` still refuses `template_version`.

The in-memory `TemplateRegistry` applies the same rules for unit tests and the eval harness,
and refuses to be constructed in the production profile.

### §6 Slot provenance (owner decision 2026-12-02)

- `PatientText`: everything a patient typed or said. Not a `str`; prints as a redacted
  marker; only `.raw` reads it (rules engine, parsers, lookups). No conversion to a slot.
- `SystemSlot`: created only through a private mint token, by:
  DB lookups (`appointment_slots()`: provider name, date and time by appointment id through a
  **registered** reader; the caller never supplies a value; another patient's appointment is
  refused); configuration readers (`config_slot()`, `emergency_slots()`); validated parsers
  (`parse_date()`, `parse_time()`: only a `date` / `time` comes out); the OTP generator
  (`new_otp()`). Configuration and the OTP generator are system data alongside the two sources
  the owner named; they carry no patient input.
- Each slot carries an HMAC tag (process-local key) over type, value and source; the gate
  re-verifies it, so a value mutated after minting is refused. Subclassing, pickling and `str`
  subclasses as values are refused. The in-memory reader refuses the production profile.
- The gate's rendered-message content scan stays as a second layer.
- **Residual risk:** Python cannot stop code that deliberately imports the module's private
  names. A static test fails if `_MINT`, `_mint(` or `_KEY` appears outside `provenance.py`,
  and a new mint function is a reviewed change to that one file.

### §7 Outbound gate

One check for every patient message on every channel, fail closed, audited **before**
delivery (no audit, no send; H15-C3): channel and language known; no human takeover;
template approved and current (`TemplateStore`); allowed on the channel; PHI templates only
to the session's verified patient; exact slot set, each a verified `SystemSlot` of the declared
type; rendered display and TTS forms scanned by the detectors; any non-template text needs the
runtime model guard. There is none in part 1, so such text is blocked, and patient text is
never accepted as extra text. Voice gets the TTS form. Every block alerts the front desk.

### §8 Identity verification

MRN or registered phone, plus date of birth; then a one-time code sent through the gate to the
**registered** phone (mock SMS outbox, ADR 0008). Same answer whether or not the details
matched. Three failures lock the session and the identifier for 15 minutes, with the
"locked" template and a front-desk alert. Every attempt is audited without MRN, phone, date of
birth, code or session reference. An unaudited attempt does not proceed. The session is bound
to one patient id, and the gate enforces it for PHI templates.

### §9 Evaluation wiring (owner decision 2026-12-02)

- **M-08** is measured on **rules only**, labelled "partial: the classifier union arrives in
  part 2". Two rows: triage cases, and red-flag calls (caller turns with session context, any
  turn escalating = escalated). False-positive rates are reported.
- **M-21** uses the rules route as a **labelled stand-in** for the Phase 8 triage draft
  (emergency → emergency, urgent review → urgent, nurse review → soon, routine → routine).
- Iteration and tuning use train/dev only. The frozen test splits run **once**, at the end of
  part 1. Unit tests build reports on the dev split only. Any lexicon change after the test
  run is labelled post-hoc.

## Consequences

- A message mentioning a red-flag term never goes unseen, and suspected-cancer signs no longer
  send patients to 1122.
- Adjacent-only negation over-escalates some explicit denials ("no chest pain or
  breathlessness" → EMERGENCY on train/dev). That is the owner's chosen trade-off.
- Lexicon recall depends on spelling coverage. The dev check and the smoke tests found
  `seene`/`seenay` (vs `sine`), `sir` (vs `sar`) and `shadeed` gaps, which were fixed. More
  will exist; the part 2 classifier is the second net.
- Templates now need a DB round trip at send time. Part 2 adds the guard service and registers
  it in `clinic.guard_models`; until then production can approve nothing.
- Revisit: the borderline routes in §2; a stand-in or clinician review of the lexicon and
  templates (ADR 0005); the Urdu TTS forms (native-speaker check, Phase 7).

## Evidence

- Train + dev only (rule 8), lexicon v2: triage red-flag recall 76/76; urgency × route:
  emergency → EMERGENCY 65/65, urgent → URGENT_REVIEW 8, urgent → EMERGENCY 3 (two resolved-TIA
  cases and one early-pregnancy spotting case, both emergency by the owner's list). Non-red-flag
  cases: ROUTINE 85, NURSE_REVIEW 18, EMERGENCY 2 (vasovagal faint "behosh", and "no chest pain
  or breathlessness"). Calls: 8/8 red-flag calls escalated, 0/43 other calls.
- Warm latency on train + dev texts (median of 3 per message): p50 2.0 ms, max 3.2 ms; a
  10-turn session < 10 ms (tested).
- Tests: `tests/safety_core/` (engine, provenance, templates in memory and in Postgres, gate,
  escalation, identity, Postgres adapters) and the Phase 5 safety tests in `tests/safety/`.
- Lexicon v3, dev only (no frozen set run): see §Evidence (v3) below.
- Frozen test split, run once (2026-12-02, commit e7c0c36): **M-08 triage 30/49 (61 %) FAIL**,
  calls 4/4; **M-21 stand-in: 18/43 emergencies routed routine FAIL**. The rules alone do not
  generalise beyond the train/dev families; see PROGRESS.md and `eval/results/2026-12-02/`.

### Evidence (v3, dev only; no frozen set was run)

- 60 new dev cases (`triD`, 44 red flags, all four language mixes) were written **before** the
  v3 rules: baseline (v2) recall **25/44 (57 %)**, after v3 **44/44** (rules written after seeing
  them, so this overstates generalisation).
- A **blind probe** of 24 more dev cases (`triE`, 19 red flags) written after v3 was frozen
  scored **11/19 (58 %)** once. Tuning on its misses (generic concept gaps plus the `nai`/`ne`
  collision) brought it to 19/19, but it is no longer blind. Conclusion: rules alone still
  generalise poorly to new phrasing; the part 2 classifier is the necessary second net.
- Whole triage train+dev after tuning: red flags 139/139 escalated; non-red-flag 126 → routine
  96, nurse review 28, emergency 2. Calls: 8/8 red-flag calls, 0/43 others.
- The original triage test split and `triage_v2` were not opened or run (owner instruction):
  the final runs follow part 2 (original test labelled post-hoc, `triage_v2` the clean measure).
