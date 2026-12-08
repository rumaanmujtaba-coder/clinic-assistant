# ADR 0029: Post-ASR drug-name correction against the formulary

- **Status:** Accepted (written on branch `phase14-drugnames` as draft-phase14-drugnames; merged
  to `main` and numbered 2026-12-08). One open owner decision (see "Open").
- **Date:** 2026-12-08
- **Deciders:** Rumaan Mujtaba
- **Related:** ADR 0004 (ASR selection, drug baseline 0/7), ADR 0025 (clinic-asr),
  urdu-script-convention §4.1, metrics-spec M-07 / M-23, hazard H08 (misread drug name; the
  brief said "H07", but in the hazard log H07 is hallucinated note content and drug-name errors
  are **H08**: this ADR uses H08).

## Context

The deployed ASR (whisper-large-v3-turbo + awaaz Urdu LoRA, auto language, no prompt) writes
English drug names spoken inside Urdu in Urdu script, and often mishears them: on the 12 spike
clips, 0/7 drug mentions come out as the formulary name (2/7 match script-insensitively). A
formulary prompt helps (3/7) but contained the test drugs and pushes Urdu into Latin. M-23 needs
a speech component that beats the off-the-shelf baseline on held-out data. Rules: 1 (staff-facing
only), 3 (draft → approved for anything filed), 4 (traceable), 5 (offline, no model), 7, 8.

## Options considered

1. **Formulary prompt to Whisper.** Rejected as the component: upper bound inflated by
   test-drug leakage, changes script behaviour for all text, gives no confidence or audit trail.
2. **LLM post-correction.** Rejected: could invent names (H08), needs a model call per
   transcript, not deterministic.
3. **Deterministic lexicon matcher with phonetic keys, conservative thresholds** (chosen).

## Decision

### §1 Module and interface

`services/speech/drugnames/` (standalone; nothing else imports it yet):
`correct(text) -> CorrectionResult` with `original_text` (unchanged), `mentions` (span,
original, action, formulary name + ids, confidence, cues, alternatives, reason), `marked_text`,
`to_audit()` (+ `algorithm_version = drugnames-v1`, formulary sha256). Pure function of text and
`datasets/formulary/formulary.csv`; no model, no network, no logging of text. ~10–40 ms per
utterance on CPU.

### §2 Matching

- Tokens in any script. Urdu script → Roman by a letter table (consonants exact, vowel letters
  approximate); Devanagari → Roman by the existing `services.safety.translit.to_roman`.
- Consonant **skeleton** shared by all scripts (`Ciproxin` = `Cyproxin` = `سپروکسن` =
  `सिप्रोक्सिन` = `sprksn`); weighted edit distance (same sound class 0.5: p/b/f, t/d, k/g,
  s/z/sh/ch/j, r/l, m/n); a 0.10 penalty when the first consonant changes class.
- Spans of 1–3 tokens (ASR splits names); a multi-token span may not contain an ordinary word;
  dose/form words and numbers are never part of a span.
- Lexicon: generic + brand names in Latin + the formulary's Urdu spellings (652 surfaces).

### §3 Decision rules (thresholds)

| Outcome | Rule |
|---|---|
| `matched` (text unchanged) | Exact Latin formulary name |
| `corrected` | Exact Urdu-script formulary spelling; **or** fuzzy with similarity ≥ 0.85, margin ≥ 0.10 over any *other* formulary entry, formulary skeleton ≥ 4 letters, plain skeleton edit distance 0 (≥ 1 only for skeletons ≥ 6 letters), not an ordinary word, **and** a dose/form/medicine cue within 3 tokens — or, without a cue, similarity ≥ 0.95 and skeleton ≥ 5 letters |
| `flagged` ("possible drug name: X?") | Anything else at similarity ≥ 0.67 with a cue (≥ 0.80 for Latin-script spans), or ≥ 0.85 without one (≥ 0.90 Latin); short names (skeleton < 4) and ordinary words only with a cue |
| nothing | Below that |

- **Ordinary words** never get replaced: a hand list plus every word occurring ≥ 2 times in the
  **train** splits of calls / consultations / triage (`scripts/speech/build_drugname_vocab.py`,
  2,090 words; dev/test never read).
- **Cues:** mg, ml, tablet, capsule, syrup, goli, dawai, دوائی, گولی, شربت, ڈوز, ایم جی,
  prescription, refill, medical store, an exact drug name nearby, … (`vocab.py`). Bare numbers
  are **not** cues (times, BP values, phone numbers created false flags).
- Values set on DEV only. Evidence for the conservative choices:
  - Without the strict-edit rule, spike clip12 `اپراکس` (Ciproxin said) was **replaced by
    Plavix** (similarity 0.88). With it: flagged.
  - Allowing no-context replacement for 4-letter skeletons raises simulated accuracy
    (Devanagari 0.64 → 1.00, Urdu perturbed 0.58 → 0.92) but **replaces Roman Urdu "kahin
    khara" with Concor** in a DEV consultation. Kept at 5.

### §4 Safety (H08) and how text flows

- Every output name is a formulary name; re-checked when a mention is built (`NotInFormulary`).
- **There is no unmarked corrected text.** `marked_text` renders
  `⟦Ciproxin · corrected, heard "Cyproxin"⟧` and `heard ⟦possible drug name: X? · unconfirmed⟧`,
  so any downstream text shows the correction as a correction and the original beside it.
  Clinician views show `original_text` next to `marked_text` (convention §4.5).
- Corrections are **suggestions for staff** (convention §4.1). Anything filed (note, refill
  request) stays a draft until approved (rule 3). Never patient-facing (rule 1): patient replies
  remain approved templates; a drug name in a patient reply is a slot from system data, never
  from this module.
- Red-flag rules keep running on the **original** transcript (the correction must not change
  what the rules see; integration runs them on both and unions).
- Safety tests: `tests/speech/test_drugnames_safety.py` (marked `safety`): non-formulary names
  never output (seeded fuzz in three scripts), low-confidence / short / ambiguous matches flagged
  not replaced, look-alike ordinary words not replaced without context (nor with it), originals
  always shown, vocab built from train only.

### §5 DEV results (indicative, `eval/speech/results/2026-12-08/drugnames_dev.md`)

| | Baseline | ASR + correction | False corrections |
|---|---|---|---|
| Spike clips, real audio, 1 speaker (7 mentions) | 0/7 | **2/7** (+0 flagged right, 5 missed) | 0 |
| DEV scripts, **simulated** ASR spellings (320 mentions) | 0/320 | **227/320** (71 %); 70 flagged, 23 missed | 0 |
| DEV scripts as written (64 mentions, 597 turns) | 64/64 | 64/64 | 0; 14 flags on non-drug words (2.3 / 100 turns) |

The simulated variants come from rules written by the same author as the matcher: they
overstate real performance. The spike shows the hard part: names heard as different words
(`گھرپن` for Brufen, `رائے سے` for Risek, `glucose` for Glucophage) are not recoverable from
text alone and must stay "unrecognised" (H08-C2).

### §6 Integration on main (merge session 2026-12-08)

- **Transcript path, voice and chat.** Every patient line goes through
  `services.speech.drugnames.transcript.annotate()` in `ChatEngine.turn` (typed chat and every
  voice final, which use the same engine) and in `VoiceBrain.listen` (staff takeover). The
  result is stored with the line in `chat_messages.drug_names` (migration 0017; CHECK: patient
  lines only) and audited as `transcript.drug_names` (versions, sources, formulary ids, actions;
  **no text**, H11-C6). The rules, classifier, guard B and intent keep reading the original text.
- **Staff-facing only.** `messages(..., staff=True)` (front-desk conversation view only) adds the
  marked text, corrections and flags. The patient's own view never gets them (rule 1).
- **Patient medication list first (route a).** After identity verification the line is matched
  against the verified patient's ACTIVE medications first, then the full formulary; before
  verification only the formulary (no PHI-derived matching). Each mention carries its source
  (`patient_list` / `formulary`). An exact full-formulary name always wins over a patient-list
  fuzzy correction, so a caller naming a medicine not on their list is never "corrected" to one
  that is.
- **Never blocks.** A corrector or formulary fault stores `{"unavailable": true}` ("drug-name
  check unavailable") and the turn continues.
- Not done: ASR model id / revision in the audit entry (the engine does not know it; the voice
  call record has it), and the web UI rendering of the marked text (the API returns it).

### §7 Voice read-back (owner conditions 2026-12-08, rule 1)

Built exactly to the four conditions:
1. **Typed slot.** New slot type `drug_name` (Python `SLOT_TYPES` and the database
   `slot_types()`, migration 0017). Its value is minted only by
   `provenance.formulary_drug_slot(formulary_id, name)`, a formulary lookup that stores the
   formulary's own canonical Latin string; PatientText, str subclasses, unknown ids, another
   row's name or any extra text are refused. The gate re-validates it against the formulary.
   Rendering: EN and UR TTS = the Latin name (the formulary has no Devanagari: listening check
   pending), UR display = the formulary's Urdu-script surface.
2. **One template.** `voice.drug_readback` ("Did you say {drug_name}? Press 1 for yes, or 2 for
   no."), voice only, `phi_level: none`. The database refuses a `drug_name` slot in any other
   template key, and any other slot schema in this one (trigger, migration 0017).
3. **Narrow gate exception** (`services/safety/gate.py`, `DRUG_READBACK_KEY`): only for that key
   with exactly `{drug_name: drug_name}`, only the `content.drug_name` finding is dropped; dose,
   frequency, diagnosis, prescription and H03-C11 checks run on the full rendered text, and the
   template text around the slot is scanned with every check including drug names. Every other
   template is unchanged (same code path as before).
4. **Safety tests:** `tests/safety/test_h08_drug_readback.py` (27; two gate mutations caught).

**Resolved (owner 2026-12-08):** the shared safety fixture and the H12-C4 voice-slot test admit
ONLY this template with ONLY its `drug_name` slot (narrow); `validate_template` refuses
`drug_name` anywhere else (`template.drug_name_slot_not_allowed`). The owner also approved the
two implementation choices: exact formulary name beats the patient-list correction; only
"1"/"2" answer a read-back.

Flow (`VoiceBrain`): a `medication_refill_request` whose last patient line has exactly ONE
recognised (matched / corrected) mention alerts staff and the nurse first
(`drug.unconfirmed`), then reads the name back and offers 1 / 2. Key or spoken digit "1" →
`drug.caller_confirmed` (still a staff-review item, never an action); "2" →
`drug.unrecognised`; any other reply (including spoken "yes" / "haan", not matched yet) goes
through the full pipeline and the medicine stays unconfirmed. Never retried with the next suggestion. Flagged, several or no mentions: no read-back,
the normal clinical hand-off. Until the owner approves the template through guard B the gate
refuses it and the caller gets the clinical hand-off.

## Consequences

- M-07 (> 90 %) is **not** in reach from text correction alone on real Urdu audio: 2/7 on the
  spike. The component beats the baseline (M-23 asks for that), but M-07 likely also needs a
  biased decoding / constrained re-scoring option (Phase 17 owner decision), measured on the
  held-out recordings.
- Held-out evidence: `datasets/speech_recordings/` kit (60 utterances, dev 30 / test 30, test
  sheet frozen by checksum); recordings by 2–4 colleague readers are an owner task.
- Formulary Urdu spellings are unreviewed (formulary README); better spellings improve exact
  matches directly.

## Owner decisions (2026-12-08)

1. **Safety test example corrected (owner-approved; the drafting error was the author's).**
   "Cefixem" has the same skeleton as cefixime and a dose cue, so replacing it is correct. The
   example is now "Cefikem" (one sound edit, 5-letter skeleton). The test's purpose is unchanged:
   low-confidence cases are flagged, not replaced. Thresholds are unchanged.
2. **Hazard H08** (not H07) confirmed.
3. **Routes to M-07, built at the merge** (docs/notes/phase14-merge-notes.md):
   - match against the verified patient's own medication list first;
   - confirm a recognised drug back to the voice caller before acting on it;
   - ASR prompt biasing with formulary terms, combined with correction.

**Voice read-back: when the drug name counts as system data** (owner, 2026-12-08; rule 1).
All of these must hold. It is built at the merge on main, not on this branch.

1. **Typed slot.** The slot is a typed drug-name slot that can only be created by a formulary
   lookup and holds the canonical formulary name. It is never created from caller text.
2. **One template.** It is used only in ONE dedicated, approved read-back template ("Did you
   say X? 1 yes, 2 no"). The template is a question, never advice.
3. **Narrow gate exception.** The outbound gate's drug-name check gets an exception for exactly
   that template + slot type.
   - The dose, frequency and diagnosis checks still apply in full.
   - Every other template still blocks drug names.
4. **Safety tests:**
   - caller text can't reach the slot;
   - the exception doesn't apply to any other template;
   - a read-back with a dose or frequency is still blocked.

## Open

- Whether a no-context replacement for 4-letter skeletons is ever acceptable (§3 evidence says
  no on DEV).
