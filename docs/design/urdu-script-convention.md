# Urdu script convention (transcription, normalisation, display, speech)

- **Status:** Adopted (Phase 0 Step 0.5, decisions in ADR 0004). To be confirmed in Phase 1
  (design & hazards). Findings are **indicative: single speaker, partial**.
- **Date:** 2026-12-01
- **Evidence:** `eval/spikes/results/asr_scores.json`, `eval/spikes/results/tts_kokoro.json`
  (DEV-ONLY single-speaker spike data: indicative only, ADR 0005).

## 1. The convention

Callers in this clinic speak Urdu, English and a mix of the two. Text reaches us in three
scripts: Urdu script, Latin (English and Roman Urdu), and, from some ASR models, Devanagari.

**Reference transcripts and labelled data are written with Urdu words in Urdu script and English
words in Latin script.**

Example (clip08): `مجھے Augmentin کی dose کے بارے میں پوچھنا تھا، کیا appointment کل ہو سکتی ہے؟`

- Drug brand names, units and English loanwords that the speaker said in English stay in Latin:
  `Ciproxin 500 mg`, `appointment`, `booking`.
- Roman Urdu typed by patients is kept as typed. It's labelled `roman_ur`, not converted.

## 2. Normalisation (before any comparison, matching or scoring)

The reference implementation is `eval/spikes/score_asr.py::normalise`. Phase 3 will make it a
shared library.

1. Unicode NFKC.
2. Map Arabic letter variants to Urdu:
   - `ي ى → ی`
   - `ك → ک`
   - `ه ة ۃ → ہ`
   - `أ إ ٱ → ا`
   - `ؤ → و`
   - `ۓ → ے`
3. Strip diacritics (harakat, superscript alef, Quranic marks) and tatweel `ـ`.
4. Map digits: Arabic-Indic `٠–٩` and Extended Arabic-Indic `۰–۹` → ASCII. Map simple number
   words to digits (`five hundred → 500`, `دس → 10`).
5. Remove punctuation, including `، ۔ ؟`. Lower-case Latin.

Two scores are always reported together:

- **WER**: script-sensitive. Penalises "اپائنٹمنٹ" when the reference has "appointment".
- **Script-insensitive WER**: both scripts are reduced to a shared consonant skeleton, so
  `appointment` matches `اپائنٹمنٹ`, `Ciproxin` matches `سپروکسن` and `dose` matches `ڈوز`. This
  measures whether the *words* were recognised, regardless of the script they came out in.

## 3. What the models actually output (spike findings)

| Model / config | Urdu clips: output script | English words inside Urdu speech | Urdu WER / script-insensitive WER |
|---|---|---|---|
| whisper-large-v3-turbo, auto language | **55 % Devanagari**, 34 % Latin, 11 % Urdu (detects "hi") | mostly lost | 0.88 / 0.85 |
| turbo, forced `ur` | Urdu script | transliterated to Urdu script | 0.29 / 0.19 (English clips break: 3.56) |
| **turbo + awaaz Urdu adapter, auto** | **100 % Urdu script** | **always transliterated to Urdu script** (10 of 16), never Latin | **0.31 / 0.20** (English clips fine: 0.15) |
| whisper-large-v3, auto | 99 % Devanagari (detects "hi") | lost | 1.01 / 1.01 |
| large-v3, forced `ur` | Urdu script | transliterated to Urdu script | 0.24 / 0.13 (3× slower) |

**Consequence:** ASR output never follows the reference convention for English words in Urdu
speech. The words come out in Urdu script (`آگمنٹین`, `ڈوز`, `پوائنٹ منٹ`). Anything downstream
that matches words must therefore be **script-insensitive**.

## 4. Consequences for the system

### 4.1 Drug-name matching from Urdu script

- In the spike, brand names were mostly not recognised as written. With turbo + the adapter,
  0 of 7 came out in Latin and 2 of 7 matched script-insensitively. Brufen came out as `گھرپن`,
  Risek as `رائے سے`, and Glucophage as `glucose`.
- A formulary prompt (Whisper `prompt_ids` listing clinic medicines) raised the hits to 3/7
  (turbo + adapter) and 6/7 (large-v3). This is an upper bound, because the prompt contained the
  test drugs. It also pushed some Urdu output into Latin script.
- **Baseline 0/7 → 3/7 with a formulary prompt** (turbo + adapter). **Post-ASR formulary
  correction from Urdu script is the Phase 14 speech component** ("baseline-beating"
  components).
- **Rule: drug mentions are matched against a formulary lexicon held in both scripts** (Latin
  brand name, plus one or more Urdu-script spellings), using skeleton or fuzzy matching. A match
  is **a suggestion for staff, never a fact.** Drug names extracted from speech always go through
  the draft → approved flow (CLAUDE.md rule 3).
- A low-confidence or unmatched drug mention is shown to staff as "unrecognised medicine".
  The system never guesses a drug.

### 4.2 Red-flag lexicon in both scripts

- The deterministic red-flag rules (CLAUDE.md rule 2) must match:
  - Urdu script (`سینے میں درد`, `بخار`)
  - Roman Urdu (`seene mein dard`, `bukhar`)
  - English (`chest pain`, `fever`)
  - the transliterated English that ASR produces (`چیسٹ پین`)
- Matching runs on normalised text and on skeletons.
- Each lexicon entry cites its guidance source (ADR 0005).
- **The rules run on every ASR output and every typed message.** The model classifier runs
  alongside them, and the results are combined as a union.

### 4.3 Dual-form templates: display vs TTS

- Kokoro has **no Urdu voice**, and it can't read Urdu script: with Urdu-script input, the Hindi
  pipeline spells out "Arabic letter alif…".
- The intelligibility proxy (Whisper round trip, script-insensitive WER) for the Hindi voices
  `hf_alpha` / `hm_omega`:

  | Input | Proxy WER |
  |---|---|
  | Devanagari transliteration | **0.02** |
  | espeak-ng Urdu phonemes from Urdu script | 0.11 |
  | Roman Urdu | 0.26 |
  | Urdu script directly | unusable |

- **Rule: every approved Urdu patient template stores two forms:**
  - a **display form** in Urdu script, for chat, SMS and web;
  - a **speech form** in Devanagari, reviewed for pronunciation, for TTS.

  Both forms are part of the approved template and are approved together. TTS never speaks
  model-generated text (CLAUDE.md rule 1).
- Slot values such as doctor names, days and times need speech-form renderings too.
- **The proxy isn't a listening test.** A human listening check of
  `eval/spikes/results/tts_samples/` is required before Urdu voice output is adopted.
- **Selected (ADR 0004):** Kokoro-82M Hindi voice `hf_alpha` with the Devanagari speech form.
  **Listening check passed** (owner, native Urdu speaker, 2026-12-01). The best sample is
  `ur1_A_devanagari_hf_alpha`. Urdu is intelligible; **quality improvement is planned for
  Phase 7**. English uses `af_heart`.
- **Licence:** Kokoro's G2P chain (espeak-ng, phonemizer-fork, espeakng-loader) is GPL-3.0. It is
  isolated in the TTS container as a separate process, not linked into project code and not
  redistributed modified; pending owner confirmation (`docs/licences.md`).
  **Mitigation:** template audio is pre-synthesised at build time from the approved speech form,
  and runtime TTS is limited to dynamic slots (names, dates, times).

### 4.4 Language and script detection in code

- The message language (`en` / `ur` / `roman_ur` / `mixed`) is decided **deterministically in
  code**, not by the LLM. The 4B got 7/12; it labelled all Roman Urdu and mixed messages `ur`.
- Method:
  - Unicode ranges: Arabic-script letters vs Latin letters vs Devanagari.
  - For Latin-only text, a **Roman Urdu lexicon** (high-frequency function words such as `hai`,
    `ka`, `ki`, `mujhe`, `kal`, `nahi`, `kya`) separates Roman Urdu from English.
  - Latin words inside Arabic-script text mean `mixed`.
- Devanagari in ASR output is treated as an ASR failure mode, not as a patient language.

### 4.5 UI: right-to-left text and a self-hosted Urdu font

- Urdu display text is right-to-left. Mixed Urdu/English strings need correct bidi handling:
  `dir="auto"` per message, and isolation (`<bdi>`) for Latin drug names and numbers inside
  Urdu text.
- Use a **self-hosted Nastaliq or Naskh Urdu font** (for example Noto Nastaliq Urdu or Noto Naskh
  Arabic, both OFL). Never use a CDN: no outbound calls (CLAUDE.md rule 5). The font's licence
  goes in the Libraries section of `docs/licences.md`.
- Staff views show the ASR transcript exactly as produced (Urdu script with transliterated
  English) **next to** the normalised and matched entities, so staff can see what was heard.

## 5. Open points

- Collect multi-speaker Urdu/English clips (Phase 3) before any ASR claim. The spike has one
  speaker and 12 clips.
- **Decided (owner, 2026-12-01; ADR 0009):** the pass rule for Urdu and code-switched WER uses
  the **script-insensitive normalised WER**. English loanwords that the ASR writes in Urdu script
  (`اپائنٹمنٹ` for "appointment") are a script choice, not a recognition error. **Strict
  normalised WER is always reported alongside.** English WER is strict. References keep the §1
  convention unchanged.
