# ADR 0025: Own speech services on DGX-3 (clinic-asr, clinic-tts, Silero VAD, template audio)

- **Status:** Accepted (owner brief, Phase 7 part 1, 2026-12-07). GPL G2P isolation **pending
  owner/legal confirmation** (`docs/licences.md`). Amends ADR 0002 (speech lines, survey).
- **Date:** 2026-12-07
- **Deciders:** Rumaan Mujtaba

## Context

Phase 7 needs our own ASR and TTS on DGX-3 (ADR 0020 §1: speech stays ours). Models were selected
in ADR 0004: whisper-large-v3-turbo + the awaaz Urdu LoRA (auto language), Kokoro-82M (`af_heart`
EN; `hf_alpha` with Devanagari input for Urdu), Silero VAD at 400 ms. Applicable rules: 1 (TTS only
speaks approved text), 5 (offline, licensed open weights), 6 (synthetic data only), 7 (safety
tests extended, not loosened), 11 (explicit caps), 15 (no 4B model involved).

## Options considered

1. **Serve ASR with vLLM** (as the LLMs). vLLM's Whisper support does not take our merged LoRA
   path or streaming partials cleanly, and its API-server overhead was ≈3.5 GiB per server
   (ADR 0002). Rejected.
2. **Small FastAPI servers in PyTorch, behind the existing preflight entrypoint** (chosen).
   Same H14 checks as every GPU service; the cap is the PyTorch per-process memory fraction.
3. **TTS in the backend process.** Would link the GPL-3.0 G2P chain into project code. Rejected.

## Decision

### §1 Services (`deploy/compose.yaml`, profile `app`, `restart: unless-stopped`)

| Service | Image (built offline from local images) | Model (manifest pins) | GPU cap | Seqs / length | Host `mem_limit` |
|---|---|---|---|---|---|
| clinic-asr | `clinic-asr:0.1` = clinic-vllm:0.27.1 + silero-vad 5.1.2 | turbo `41f01f3f…` + awaaz LoRA `cecf53b6…`, merged at start (160 matrices, refuses on any unmatched key) | 0.0247 (3.0 GiB) | 4 streams / 224 tokens | 3g |
| clinic-tts | `clinic-tts:0.1` = clinic-spike:0.1 (Kokoro, misaki, espeak-ng, spaCy) | Kokoro-82M `f3ff3571…` | 0.0165 (2.0 GiB) | 4 / 1000 chars | 3g |

- Started by `deploy/vllm/entrypoint.sh` with `CLINIC_SERVER_MODULE` (allowlist of the two
  modules): the same preflight (MemAvailable ≥ pool line + 6 GiB, offline env, explicit
  `--gpu-memory-utilization`) runs first. The server calls
  `torch.cuda.set_per_process_memory_fraction(util)` (refuses > 0.12), loads only the pinned
  snapshot (`local_files_only`), warms up, then writes the ready marker.
- `clinic-internal` only; no published port; the gateway never routes to them (H11-C1).
  Clients: the voice orchestrator (Phase 7 part 2) inside clinic-internal.

### §2 ASR (`services/speech/asr_server.py`)

- `POST /v1/transcribe` (16 kHz mono PCM16 WAV) and `WS /v1/stream` (PCM16 frames in; events
  `speech_start`, `partial`, `final` out).
- Streaming: Silero VAD on every 32 ms frame (`services/voice/vad.py`, CPU, packaged TorchScript
  model; 400 ms silence; speech must last 200 ms to open a turn). While the caller speaks, the
  utterance so far is decoded every 0.6 s (**partial transcripts**, so the red-flag rules can run on
  partial speech: ADR 0004). After 128 ms of silence a **speculative final** is decoded up to the
  last voiced frame; if speech does not resume it is the final, so almost nothing is left to decode
  at end-of-turn.
- Each result carries `script` (urdu / latin / devanagari / mixed, decided in code,
  urdu-script-convention §4.4) and **`suspect`**: compression ratio > 2.4 (Whisper's own
  hallucination heuristic) or the token limit reached. Suspect finals are **flagged, never
  dropped** (H01-C10); the orchestrator decides (Phase 7 part 2: ask to repeat, rules still run).
- Whisper's language token is not in transformers 5.15's `generate` output: `language` is `null`
  (open; script detection covers the routing need).

### §3 TTS (`services/speech/tts_server.py`) and the GPL boundary

- The server process imports only `kokoro.model` (Apache-2.0) through a package stub, so
  `kokoro/__init__.py` (which imports the G2P pipeline) never runs in it. It **refuses to start**
  if `misaki`, `phonemizer` or `espeakng_loader` is in `sys.modules`; `/health` reports the list
  (live test: empty).
- G2P runs in a **separate child process** (`services/speech/g2p_worker.py`, JSON lines over
  stdin/stdout). The GPL-3.0 chain exists only in the clinic-tts image (asr image and Dockerfile
  checked by test). Pending owner/legal confirmation.
- Urdu speech requires the Devanagari TTS form; Urdu-script input is refused (422).
- Kokoro's DEBUG phoneme logging is disabled (text-derived content never reaches logs, H11-C6).
- `POST /v1/speak` streams PCM16 24 kHz per phrase; `POST /v1/template` streams cached static
  audio + live slot audio; `POST /v1/prerender` builds the cache.

### §4 Pre-synthesised template audio (`services/speech/template_audio.py`)

- Every approved voice template's TTS form (EN + UR) is split into static text and `{slot}`
  placeholders. Static segments are synthesised once, stored under sha256(render version, model
  revision, voice, language, text) in the `clinic-tts-cache` volume; a per-template index records
  the approved `key`, `version` and `content_sha256` it was rendered from.
- At runtime only slot values (dates, times, names: system data, type-validated by the gate) are
  synthesised. The cache serves audio **only for exactly the approved content** the gate is about
  to deliver; a new version, a different content hash, another model revision, voice or render
  version, or a missing segment → `409 template_audio.stale|missing` (H03-C12). Changed segments
  are re-synthesised, unchanged ones reused (content-addressed).
- Build/approval step: `uv run python -m scripts.speech.prerender_templates` reads the approved,
  current versions from the database (PgTemplateStore) and posts them to clinic-tts. **Not yet
  called automatically by the approval tool**: until it is, a newly approved template is refused
  by the cache (never spoken stale) and the orchestrator must fall back to full runtime TTS of the
  gate-rendered approved text (Phase 7 part 2).

### §5 Budget (amends ADR 0002, see its "Phase 7 speech" section)

Pool lines ASR 4 GiB and TTS 4 GiB (were 3 and 2); GPU caps unchanged at 3.0 / 2.0 GiB.

## Consequences

- Voice can now be built on our own speech stack; TTS stage time-to-first-audio is ≈2 ms for
  cached template audio and 34–52 ms for a dynamic slot.
- New failure modes: Whisper hallucination on noise (flagged, H01-C10); stale cache (refused,
  H03-C12); the G2P worker dying (TTS requests fail; the container restarts on health failure).
- Resident speech costs ≈6.7 GiB of the pool. With the standalone 4B pair also running
  (11.0 + 12.6 GiB), our total would be ≈30.7 GiB, above the 28 GiB envelope: the 4B pair and
  the speech services cannot all be resident under the current declaration (owner decision if
  ever needed; the 4B pair is off by default, ADR 0016).
- Revisit: multi-speaker audio (calls/consultation recordings), the approval-tool hook, Urdu
  speech quality (Phase 7 owner item), language token.

## Evidence

- Survey and footprints: ADR 0002 "Phase 7 speech"; `eval/speech/results/2026-12-07/footprint.txt`.
- Measurements: `eval/speech/results/2026-12-07/{raw,report}.json` (method in
  `eval/speech/README.md`); summary in `docs/design/latency-budget.md` "Phase 7 part 1".
- Tests: `tests/speech/` (cache invalidation [safety], VAD, live health), `tests/serving/
  test_speech_config.py`, `tests/serving/test_preflight.py`, `tests/safety/
  test_h11_phi_leaves_premises.py` (C1 speech cases, C7 probe of both), H14 unchanged.
