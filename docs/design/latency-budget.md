# Voice turn latency budget

- **Status:** Accepted for Phase 0 (Step 0.5, 2026-12-01). **Indicative: single speaker,
  partial.** Re-measure under concurrent load in Phase 16.
- **Target:** **p95 ≤ 1.2 s** from the moment the caller stops speaking to the first audio of our
  reply.
- **Evidence:** `eval/spikes/results/*.json`. Measured on the shared DGX Spark, **one component at
  a time**, with DEV-ONLY spike data (one speaker, 12 clips; synthetic text written by Claude and
  not reviewed). See ADR 0004 and ADR 0005.

## The turn (patient voice, template-only reply)

```
caller stops ─► end-of-turn ─► ASR ─┬─► red-flag rules ───────────────┐
                (Silero VAD)        ├─► LLM intent / red-flag JSON ───┼─► template + type-validated slots ─► TTS ─► audio
                                    └─► guard on the INBOUND message ─┘      (approved text, no guard wait)
```

- **Patient replies are pre-approved templates with type-validated slots** (CLAUDE.md rule 1).
  The LLM classifies (intent, slots, red-flag suspicion); it never writes the reply.
- **The guard runs in parallel with the intent LLM** (ADR 0004). It checks the **inbound**
  message, and **the reply waits for its result**. It also checks **any non-template output** before it can reach a
  patient, but non-template output never goes to patients on the voice path.
  - A guard hit on the inbound message routes to staff and escalation, never to a model-written
    reply.
- **Red flags bypass the budget.** The deterministic rules run on every ASR output. A rule hit or
  a classifier hit routes straight to escalation (transfer to a human), and that never waits on
  the LLM. Nothing may downgrade an escalation (CLAUDE.md rule 2).

## Measured stages vs budget

| # | Stage | Selected configuration (what was measured) | Measured p50 | p95 / max | Budget |
|---|---|---|---|---|---|
| 1 | End-of-turn | **Silero VAD, 400 ms silence** (measured: 200 ms → +0.23 s, 500 ms → +0.52 s; 400 ms interpolated) | ≈0.42 s | ≈0.45 s (one outlier clip +1.3 s at 200 ms) | **0.40 s** |
| 2 | ASR | whisper-large-v3-turbo + Urdu adapter, auto language, fp16, whole utterance after end-of-turn (5–7 s clips) | 0.35 s | 0.38 s | **0.20 s** (streaming) |
| 3 | Red-flag rules | deterministic lexicon (not built yet) | ≈0 | ≈0 | 0.01 s |
| 4 | LLM classification | Qwen3-4B-Instruct-2507-FP8, full structured JSON (median 46 tokens at ≈45 tok/s) | 1.03 s | 1.74 s | **0.35 s** (Phase 6 short call) |
| 5 | Inbound guard | Qwen3Guard-Gen-4B, **in parallel with stage 4; the reply waits for it** | 0.72 s | 0.90 s | **0.35 s** (must finish within stage 4's time; output capped to the safety label) |
| 6 | Template + slots | deterministic | ≈0 | ≈0 | 0.01 s |
| 7 | TTS time-to-first-audio | Kokoro-82M: `af_heart` (EN), `hf_alpha` + Devanagari (UR). Listening check passed; slots only at runtime, template audio pre-synthesised | 0.075 s | 0.083 s | 0.08 s |
| 8 | Audio transport / playback | **not measured** (no telephony/WebRTC path yet) | (n/a) | (n/a) | 0.10 s |
| | **Total** | | **≈2.0 s today** | **≈2.7 s** | **≈1.15 s** |

**The measured path misses the target today.** It reaches about 1.15 s only if the planned levers
land:
- the Phase 6 short intent call;
- streaming ASR;
- the guard levers below, so the guard finishes within the LLM's time (0.72 s vs a 0.35 s LLM budget: **the inbound guard
  check becomes the long pole** once the LLM is shortened).

**Decision: the voice reply waits for the inbound guard result** (owner, 2026-12-01; ADR 0004).
The template reply is prepared in parallel. It isn't sent until both the red-flag rules **and**
the inbound guard have returned. Today that wait is 0.72 s p50, longer than the 0.35 s LLM
budget, so the guard is the slowest step.

Levers to keep the wait inside the budget:
1. **Cap the guard's output to the safety label**: stop after `Safety: …` (a few tokens), with no
   categories or refusal text.
2. **Streaming ASR**, so the inbound guard (and intent call) can start on partial text before
   end-of-turn.
3. **VAD tuning** (Phase 7), to recover end-of-turn time for the guard.
4. Phase 4 memory/latency tuning of the guard server (ADR 0002).

**If p95 still misses 1.2 s, report the gap. Don't remove the wait.**

## Phase 4 update (2026-12-02, ADR 0015)

Stage 5, inbound guard, label-only output (`stop` after `Safety: …`), served config, via the
gateway, one request at a time, DEV spike texts: **p50 0.220 s, p95 0.308 s** (full output:
0.438 / 0.711 s). Within the 0.35 s stage budget at p95. LLM time to first token p50 0.039 s,
p95 0.042 s. Not yet measured under concurrent load or with ASR/TTS resident (Phase 16).

## Known constraint: shared chat LLM concurrency (ADR 0016 §8, recorded 2026-12-03)

The evaluated pipeline's LLM is the other team's shared Qwen3-30B (ADR 0016). It runs
`--max-num-seqs 4`: at most 4 requests are decoded at once; the rest queue. Measured from the
host, short requests, time to first token (p50 / p95):

| Concurrent requests | Shared 30B | Own 4B (ADR 0004) | Stage 4 budget |
|---|---|---|---|
| 1 | 0.041 / 0.051 s | 0.029 / 0.031 s | 0.35 s |
| 10 | **0.52 / 0.93 s** | 0.055 / 0.076 s | 0.35 s |
| 20 | **2.01 / 2.03 s** | 0.061 / 0.089 s | 0.35 s |

- Above 4 concurrent turns, stages 4 and 5 (intent and the inbound safety call, both on this
  server) miss their budget, and the 1.2 s p95 target cannot be met. The red-flag rules are
  unaffected (no model).
- The owner has asked the other team to raise the limit. Until then, results above 4 concurrent
  turns must be reported against this constraint, not tuned around.
- Our levers: client-side priority (red-flag and voice turns first), fewer calls per turn (the
  safety call stays separate: ADR 0016 §9), and the standalone instance on a dedicated host
  (ADR 0017).

### Update 2026-12-04: models on DGX-4 (ADR 0020)

Same model, now on DGX-4 behind clinic-egress (one LAN hop). Measured from DGX-3 through the
proxy, same method, p50 / p95: **1 concurrent 0.077 / 0.160 s; 10 concurrent 0.453 / 0.924 s;
20 concurrent 1.66 / 1.94 s** (bursts 7.1 / 2.8 / 4.3 s). The hop costs ≈ 36 ms p50 / ≈ 110 ms
p95 alone (inside the 0.35 s stage budget). DGX-4 does not expose `max-num-seqs`, but at most 4
requests ran at once while up to 16 waited, so the constraint above still holds.

### Update 2026-12-04: safety checks under load, client-side limiter (ADR 0020 §8, H18-C5)

Per message the AI safety layer adds two 30B calls in parallel (red-flag classifier ‖ inbound
guard B). Our client now keeps at most 4 requests in flight (= the server's limit), queues the
rest briefly with **safety calls first**, and counts the queue wait in the 5 s call budget. A
queued safety check waits at most **3.0 s on chat/web/SMS and 1.0 s on voice**
(`CLINIC_SAFETY_WAIT_*_S`), then fails safe (hand-off with the emergency numbers + staff alert;
the rules still run). Added latency (classifier ‖ guard B, rules included), p50 / p95:

| Concurrent messages | Chat channel | Voice channel | Failed safe (chat / voice) |
|---|---|---|---|
| 1 | **0.59 / 0.70 s** | (same; no queue) | 0/20 |
| 10 | 3.42 / 3.79 s | 1.03 / 2.08 s (answered: 1.50 / 1.83 s) | **2/40 / 29/40** |
| 20 | 0.04 / 3.33 s (answered 2.02 / 3.68 s) | 0.04 / 1.20 s (answered 1.20 / 1.49 s) | **32/40 / 37/40** |

(p50 0.04 s at 20 = messages that failed fast on a full queue.) Even at 1 concurrent, 0.59 s is
above the 0.35 s LLM stage budget: the voice turn cannot meet 1.2 s p95 with these two calls
on the shared 30B, before any load.

**Honest note: 20 concurrent voice calls cannot all get real-time AI checks while the shared
server allows 4 concurrent requests.** 20 calls = 40 requests for 4 slots ≈ 5 s for the last
check; capacity is ≈ 3 messages/s. Most of those callers get the deterministic rules plus the
fail-safe hand-off (front desk), not an AI check. Closing this needs ≈ 5× the server
concurrency (the other team's `max-num-seqs`) or our own instance (ADR 0017); not tuning.

### Update 2026-12-07: classifier v5 + guard B v3 under load (ADR 0018 §11, owner decision)

Classifier v5 (≤ 5 short symptoms) and guard B v3, chat/web/SMS safety calls 4 s per attempt,
voice 2 s. Owner decision: this is a **capacity limit** of the shared server (4 concurrent
requests), not a tuning problem; no further prompt or timeout tuning. Both stay live; under load
they fail safe to the human hand-off.

| Load (production client + limiter, classifier v5 ‖ guard B v3, triage dev texts) | Messages failed safe (hand-off) | Classifier fallback | p95 added latency |
|---|---|---|---|
| chat, 1 concurrent | 0/40 (0 %) | 0/40 | 1.23 s |
| voice, 1 concurrent | 0/40 (0 %) | 0/40 | 1.29 s |
| chat, 10 concurrent | **41/80 (51 %)** | 22/80 (28 %) | 4.97 s |
| voice, 10 concurrent | **77/80 (96 %)** | 74/80 (93 %) | 5.01 s |

Capacity options, **pending owner action**: (a) the other team raises `--max-num-seqs` on the
shared server (requested); (b) our own 30B on DGX-3 via the standalone profile (ADR 0015/0016).

### Update 2026-12-07: own speech services measured (Phase 7 part 1, ADR 0025)

clinic-asr and clinic-tts running as services (caps, offline, clinic-internal), measured from a
client on clinic-internal (`eval/speech/`). **DEV-ONLY: 12 spike clips, one speaker; calls and
consultation DEV sets are text-only, so no other audio exists yet.** Streaming at real-time pace,
400 ms silence.

| # | Stage | Measured p50 | p95 (max) | Budget | |
|---|---|---|---|---|---|
| 1 | End-of-turn (Silero, 400 ms): EOT event after the last voiced frame | 0.384 s | 0.384 s | 0.40 s | within |
| 2 | ASR final after end-of-turn (streaming, speculative final used 12/12) | **0.038 s** | **0.54 s** (0.55) | 0.20 s | p50 within; **p95 misses** (2 clips: the GPU was busy with a partial/spec decode, or speech resumed) |
| 1+2 | Last voiced frame → final transcript | 0.39 s | 0.89 s | 0.60 s | p95 misses |
| 2 | ASR whole utterance (non-streaming, 36 runs) | 0.26 s (RTF 0.042) | 0.30 s (RTF 0.056) | (n/a) | Phase 0: 0.35 s |
| 7 | TTS first audio, **cached template** (`/v1/template`, EN and UR) | **0.0017 s** | 0.0023 s | 0.08 s | within |
| 7 | TTS first audio, **dynamic slot** (`/v1/speak`: date, time, name; EN/UR) | 0.034–0.052 s | 0.035–0.054 s | 0.08 s | within |
| 7 | TTS first audio, whole sentence at runtime (EN) | 0.056 s | 0.059 s | 0.08 s | within |

First partial transcript ≈0.61 s after speech start, then every ≈0.6 s (≈7 per clip): the
red-flag rules can run on partial speech once the orchestrator exists (Phase 7 part 2).
Stages 4/5 (two safety calls on the shared 30B, 1.23–1.29 s p95 at 1 concurrent, v5) still
dominate the turn; with stages 1+2 at 0.89 s p95 the 1.2 s p95 target is **missed** today.

### Update 2026-12-08: the whole voice call, end to end (Phase 7 part 2, ADR 0026)

Real calls through the gateway (`eval/voice/call_client.py`, results in
`eval/voice/results/2026-12-08/`): browser-equivalent client → clinic-voice → clinic-asr /
clinic-tts / Postgres / shared 30B (DGX-4). **DEV-ONLY: 12 spike clips (one speaker) + one
synthetic TTS red-flag utterance; never accuracy claims.** End of speech = last voiced frame sent.

| Measure | p50 | p95 | Notes |
|---|---|---|---|
| End of speech → first audio byte, 1 caller (12 turns) | **1.26 s** | **1.90 s** | target p95 1.2 s **missed**; 2/12 turns no reply within 20 s (two-utterance clips; see PROGRESS) |
| … 1 caller, burst (2 turns) | 1.26 s | 1.78 s | |
| … 4 callers (capacity; 8 calls) | 2.28 s | 3.16 s | 2/8 no reply within 20 s |
| … 5 callers (10 calls: 2 busy) | 2.26 s | 3.54 s | 5th caller gets `busy` + front-desk fallbacks |
| … 10 callers (20 calls: 12 busy) | 2.29 s | 3.64 s | capacity 4 (ADR 0025 ASR streams) |
| Server stage: brain (rules + classifier v5 + guard B v3 + intent + gate), 4-10 callers | 1.06-1.19 s | 1.96-2.57 s | dominated by the shared 30B; approx. (metrics window) |
| Server stage: speak (cached template / TTS first byte + transport), 4-10 callers | 3.3-3.7 ms | 147-222 ms | p95 = runtime TTS (dynamic slots / fallback) |
| Barge-in: speech onset → `stop` at the client (12 clips) | **163 ms** | **197 ms** | VAD minimum speech 200 ms dominates; 0 audio after stop |
| Red flag on a PARTIAL: emergency raised at | 5.33 s into 9.38 s of speech (5/5 runs) | | **before end of speech**; emergency audio 3.1 ms later (p50) |

**Re-run 2026-12-08 after the no-silence watchdog** (`eval/voice/results/2026-12-08-rerun/`,
single caller, same DEV clips): end of speech → first audio **p50 1.24 s / p95 1.82 s**, 12/12
turns answered; → first real reply (not the hold) p50 1.43 s / p95 2.59 s; 1/12 turns played
"one moment please" first, 0 went to staff. Barge-in 164 / 198 ms; red flag on a partial 5/5
before end of speech, emergency audio +3.0 ms. The earlier "2/12 no reply" was mostly a
measurement-client artifact (it stopped streaming audio 0.2 s after the clip, so clips with
< 400 ms trailing silence got no end-of-turn); the client now streams silence like a microphone.

End-of-turn + ASR final ≈ 0.4-0.9 s and the brain ≈ 1.1 s p50 add up to the single-caller p50;
the 1.2 s p95 target needs the levers below (parallel safety calls, a closer/larger-capacity
classifier). Server-stage slices are approximate (`/voice/metrics` keeps the last 50 calls; the
1-caller slice was not captured).

### Update 2026-12-22: voice call fixes (ADR 0030)

Not re-measured (no live tests this session). Expected effects: constrained replies on calls
(keypad digits, "yes", option numbers) now wait for classifier v5 + guard B on the option text
(≈1.2-1.3 s p95 at one call, above); under load the 1.5 s "one moment please" can play on them
and more turns fail safe to staff (H18-C5). The VAD minimum speech rises from 200 to 250 ms (EN)
/ 300 ms (UR) and the barge-in profile needs 400 ms of clear speech: barge-in stop latency
(measured 164 / 198 ms) is expected to rise by about 50-200 ms. End of turn stays at 400 ms. The
no-speech probability costs one extra decoder step per final (not measured).

## Levers (in order of expected gain)

1. **Phase 6: shorten the intent call (stage 4: about −0.7 s).** Use a constrained choice for
   intent (one enum token or logprobs, about 0.1 s), and request slots only when the intent needs
   them (booking flows).
   - **Language and script detection is done in code** (Unicode ranges + a Roman Urdu lexicon),
     not by the LLM, which got 7/12.
   - *Tried:* vLLM's per-request `disable_any_whitespace`. No effect in 0.27.1.
2. **Streaming ASR (stage 2: about −0.2 s).** Decode in chunks during speech, so only the last
   ≈1 s remains at end-of-turn.
3. **Speculative classification on partial transcripts (stages 4 and 5).** Start the intent call
   and the inbound guard before end-of-turn, then confirm them at the end.
4. **End-of-turn tuning (stage 1, Phase 7).** Start Silero at 400 ms and tune per language.
   smart-turn-v2 isn't selected (5/12 finished utterances judged "incomplete"); revisit
   turn-detection models in Phase 7.
5. **Pre-synthesised template audio (stage 7).** Approved template audio is rendered at build
   time. Runtime TTS covers only dynamic slots, which also limits the runtime use of the GPL
   espeak-ng G2P chain (`docs/licences.md`).
6. **Immediate acknowledgement** (a short approved "جی، ایک لمحہ" / earcon). It hides latency but
   is an outbound patient message. **Needs an owner decision** (safety rule).

## Caveats

- Single speaker, 12 clips, synthetic text. Every number is **indicative**.
- No GPU contention was measured: each component ran alone. Phase 16 must repeat this with all
  resident services running.
- The memory footprints measured in the same runs exceed the ADR 0002 lines (see ADR 0002
  "Measured footprint").
