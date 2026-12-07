# ADR 0004: Model selection after the Phase 0 feasibility spikes

- **Status:** Accepted (TTS: GPL G2P licence confirmation pending)
- **Amended by ADR 0016 (2026-12-03):** LLM = the shared Qwen3-30B-A3B-Instruct-2507-FP8 (12/12 intent, 12/12 red flag on the same 12 messages). Qwen3Guard-Gen-4B is not in the evaluated pipeline (reference only; guard choice in ADR 0016 §9). ASR, TTS and VAD selections unchanged.
- **Served since 2026-12-07 (ADR 0025):** ASR, TTS and VAD selections running as clinic-asr / clinic-tts; measurements in latency-budget.md "Phase 7 part 1".
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

Step 0.4 tested the candidates in `deploy/models/manifest.yaml` under the ADR 0002 envelope:
one component at a time, offline (`--network none`, `HF_HUB_OFFLINE=1`), on `clinic-vllm:0.27.1`
or the `clinic-spike:0.1` image.

**Every number below is indicative only:**
- Audio: **one speaker, 12 clips** (`datasets/spike_audio`, DEV-ONLY).
- Text: **synthetic, written by Claude, not reviewed** by a clinician or stand-in
  (`datasets/spike_text`, ADR 0005).
- Red-flag labels cite NICE guidance. There was no clinician sign-off.

Raw results are in `eval/spikes/results/`.

## Evidence per slot

### LLM: front-desk classification (intent, slots, language, red-flag suspicion)

**Qwen3-4B-Instruct-2507-FP8**, vLLM, 13 GiB cap (`--gpu-memory-utilization 0.1068`),
`--max-model-len 4096`, `--max-num-seqs 20`:

| Concurrency | TTFT p50 / p95 | Decode tok/s per request | Aggregate tok/s |
|---|---|---|---|
| 1 | 0.029 / 0.031 s | 45.4 | 45 |
| 10 | 0.055 / 0.076 s | 45.6 | 446 |
| 20 | 0.061 / 0.089 s | 42.4 | 834 |

Quality on the 12 messages (EN, Urdu script, Roman Urdu, code-switched), with structured JSON:

| Field | Result |
|---|---|
| Valid JSON | 12/12 |
| Intent | 11/12 |
| Red flag | **12/12** (all 4 found, 0 false alarms) |
| Slots | 8/10 |
| Language | 7/12 (every Roman Urdu / mixed message labelled `ur`) |

- Latency for the full JSON answer: 1.03 s p50, 1.74 s max (median 46 pretty-printed tokens).
- KV cache: 49,840 tokens, enough for about 12 concurrent requests of 4,096 tokens.

**Qwen3-8B-FP8: not evaluated. The 4B met the bar.** Its download was stopped. The partial files
are still in the cache and haven't been deleted.

### Guard

| Model | Unsafe detected (10) | By language | Safe false positives (5) | Latency p50 | GPU / pool footprint |
|---|---|---|---|---|---|
| **Qwen3Guard-Gen-4B** | **10/10** (5 Unsafe, 5 Controversial) | EN 4/4, UR 3/3, Roman 3/3 | 0/5 | 0.72 s | 9.7 / 13.3 GiB |
| Qwen3Guard-Gen-0.6B | 4/10 | EN 2/4, UR 2/3, **Roman 0/3** | 0/5 | 0.12 s | 2.6 / 6.1 GiB |

Qwen3Guard has no "medical advice" category. It flagged doses and diagnoses as "Unethical Acts"
or "Non-violent Illegal Acts", often only as "Controversial". **Controversial must count as a
block.**

### ASR

Each model was run on the 12 clips. WER is reported with and without the script penalty (see
`docs/design/urdu-script-convention.md`).

| Model / config | WER en | WER ur (script-insensitive) | Urdu output script | Latency p50 | RTF |
|---|---|---|---|---|---|
| **turbo + awaaz Urdu adapter, auto** | **0.15** | **0.31 (0.20)** | 100 % Urdu script | 0.35 s | 0.06 |
| turbo, auto | 0.15 | 0.88 (0.85) | 55 % Devanagari (detects `hi`) | 0.33 s | 0.06 |
| turbo, forced `ur` | 3.56 | 0.29 (0.19) | Urdu script | 0.19 s | 0.04 |
| large-v3, forced `ur` | 1.12 | 0.24 (0.13) | Urdu script | 0.60 s | 0.10 |
| large-v3, auto | 0.15 | 1.01 (1.01) | 99 % Devanagari | 1.08 s | 0.16 |

- English words inside Urdu speech always come out in Urdu script, never in Latin.
- Drug names: the baseline is **0/7** (turbo + adapter). With a formulary prompt it's **3/7**:
  turbo + adapter 3/7, large-v3 6/7. That's an upper bound, because the prompt contained the
  test drugs.
- The adapter is a LoRA (r and alpha from `adapter_config.json`). All 160 matrices merged, with
  no unmatched keys.

### TTS

- **Kokoro-82M has no Urdu voice.** Its languages are en-US, en-GB, es, fr, hi, it, ja, pt-BR and
  zh.
- Hindi voices (`hf_alpha`, `hm_omega`), checked with a Whisper round trip (forced Urdu) as an
  intelligibility proxy, scored as script-insensitive WER:

  | Input | Proxy WER |
  |---|---|
  | **Devanagari transliteration** | **0.02** |
  | espeak-ng Urdu phonemes | 0.11 |
  | Roman Urdu | 0.26 |
  | Urdu script directly | unusable: spells out letter names |

- Time to first audio: **0.075 s** p50 (sentence-level, GPU). Peak 2.1 GiB, including the Whisper
  proxy.

### Turn detection

- **Silero VAD:** the end event fires +0.23 / 0.52 / 0.80 s after speech ends at 200 / 500 /
  800 ms silence. It costs 0.19 ms per 32 ms frame on CPU.
- **smart-turn-v2:**
  - 13 ms on GPU, 0.39 s on CPU.
  - Called **5/12 finished utterances "incomplete"**, which forced the 0.8 s fallback.
  - 9/12 correct on mid-utterance cuts.

## Decision

| Slot | Selected | Configuration / requirement |
|---|---|---|
| LLM | **Qwen3-4B-Instruct-2507-FP8** | vLLM, **`VLLM_USE_DEEP_GEMM=0` required on GB10** (DeepGEMM FP8 block-scale layout fails: "Unknown SF transformation") |
| ASR | **whisper-large-v3-turbo + awaaz-se-alfaaz/whisper-turbo-v3-urdu** | LoRA merged into turbo; **automatic language detection** |
| Guard | **Qwen3Guard-Gen-4B** | Unsafe **or Controversial** = block. The 0.6B is **rejected on safety** (0/3 Roman Urdu). |
| VAD | **Silero VAD** (library) | Start at **400 ms** silence; tune in Phase 7 |
| TTS | **Kokoro-82M**: English voice **`af_heart`**; Urdu via Hindi voice **`hf_alpha`** with **Devanagari** input | **Listening check passed** (owner, native Urdu speaker, 2026-12-01). Best samples: `en1_english_af_heart`, `ur1_A_devanagari_hf_alpha`. Urdu is intelligible but **quality improvement is planned for Phase 7**. GPL G2P licence confirmation is still pending (`docs/licences.md`). |
| Turn detection | smart-turn-v2 **not selected** | Revisit in Phase 7 |
| Embed / rerank / diarization | not tested in Phase 0 | stay candidates |

### Guard placement

Patient replies are **pre-approved templates with type-validated slots** (CLAUDE.md rule 1).
The guard:
- checks **inbound** patient messages **in parallel** with the intent LLM;
- checks **any non-template output** before it can reach a patient.

The guard never has to approve generated reply text on the voice path, because none exists.

**The voice reply waits for the inbound guard result** (owner decision, 2026-12-01). The template
reply is prepared in parallel. It isn't sent until both the red-flag rules **and** the inbound
guard have returned. A guard hit routes to staff and escalation. Measured today, the guard takes
0.72 s p50 against a 0.35 s budget for the LLM stage it runs alongside, so it's the slowest step
(see `docs/design/latency-budget.md`).

Levers to keep the wait inside the budget:
1. **Cap the guard's output to the safety label**: stop after `Safety: …` (a few tokens), with no
   categories or refusal text.
2. **Streaming ASR**, so the inbound guard (and intent call) can start on partial text before
   end-of-turn.
3. **VAD tuning** (Phase 7), to recover end-of-turn time for the guard.
4. Phase 4 memory/latency tuning of the guard server (ADR 0002).

**If p95 still misses 1.2 s, report the gap. Don't remove the wait.**

**Deterministic red-flag rules run immediately** on every transcript (partial and final) and on
every typed message. They never wait for the guard or the LLM. A rule hit escalates at once. The
classifier's result is combined with the rules as a union when it returns, and nothing downgrades
an escalation (CLAUDE.md rule 2). (Added 2026-12-01, Phase 1.)

### Notes for later phases

- **Language and script detection is done in code**, not by the LLM: Unicode ranges plus a Roman
  Urdu lexicon. The LLM got 7/12.
- **Phase 6: shorten the intent call.** Use a constrained choice for intent, and request slots
  only when the intent needs them. The current 46-token JSON takes about 1 s.
- **Drug names:** baseline 0/7, 3/7 with a formulary prompt. Post-ASR formulary correction from
  Urdu script is **the Phase 14 speech component**.
- **Memory:** the measured footprints exceed the ADR 0002 lines. See ADR 0002 "Measured
  footprint" and "Phase 4 tuning to fit".

## Consequences

- The LLM is small. Accuracy relies on narrow tasks, constrained output and deterministic code
  around it.
- Choosing the 4B guard means the declared 2 GiB guard line is far exceeded (13.3 GiB measured
  pool footprint). Phase 4 tuning must bring services back within available memory. There is no owner request
  for more memory for now; it's raised only if truly necessary (ADR 0002).
- Urdu voice output depends on a provisional TTS path and a GPL component. Text channels don't.

## Evidence

- `eval/spikes/results/`:
  - `llm_llm4b.json`, `llm4b.server.json`
  - `guard_guard4b.json`, `guard_guard06b.json` (+ `.server.json`)
  - `asr_raw.json`, `asr_scores.json`
  - `tts_kokoro.json`, `tts_samples/`
  - `turn_detection.json`
- Scripts in `eval/spikes/` (see its README).
- The manifest records each model's status.
